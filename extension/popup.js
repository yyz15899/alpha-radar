'use strict';

function utf8ToBase64(str) {
  const bytes = new TextEncoder().encode(str);
  let binary = '';
  for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
  return btoa(binary);
}

function base64ToUtf8(b64) {
  const binary = atob(b64.replace(/\n/g, ''));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new TextDecoder().decode(bytes);
}

function csvEscape(value) {
  const s = value == null ? '' : String(value);
  if (/[",\n\r]/.test(s)) return '"' + s.replace(/"/g, '""') + '"';
  return s;
}

function setStatus(msg, ok) {
  const el = document.getElementById('status');
  el.textContent = msg;
  el.style.color = ok ? '#157347' : '#b02a37';
}

async function getSettings() {
  const data = await chrome.storage.local.get(['repo', 'branch', 'token']);
  if (!data.repo || !data.token) throw new Error('请先在设置页填写 owner/repo 与 Token');
  return {
    repo: data.repo.trim(),
    branch: (data.branch || 'main').trim(),
    token: data.token.trim(),
  };
}

async function githubRequest(path, { method = 'GET', token, body } = {}) {
  const res = await fetch('https://api.github.com' + path, {
    method,
    headers: {
      Accept: 'application/vnd.github+json',
      Authorization: 'Bearer ' + token,
      'X-GitHub-Api-Version': '2022-11-28',
      'Content-Type': 'application/json',
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  let json = null;
  try { json = text ? JSON.parse(text) : null; } catch (e) { json = { raw: text }; }
  if (!res.ok) {
    const msg = (json && (json.message || json.error)) || text || res.statusText;
    throw new Error('GitHub API ' + res.status + ': ' + msg);
  }
  return { status: res.status, json };
}

async function getFile(owner, repo, path, branch, token) {
  const q = '?ref=' + encodeURIComponent(branch);
  try {
    const { json } = await githubRequest(
      '/repos/' + owner + '/' + repo + '/contents/' + path + q,
      { token }
    );
    return {
      sha: json.sha,
      content: base64ToUtf8(json.content || ''),
      exists: true,
    };
  } catch (e) {
    if (String(e.message).indexOf('404') >= 0) return { sha: null, content: '', exists: false };
    throw e;
  }
}

async function putFile(owner, repo, path, branch, token, content, sha, message) {
  const body = {
    message,
    content: utf8ToBase64(content),
    branch,
  };
  if (sha) body.sha = sha;
  return githubRequest('/repos/' + owner + '/' + repo + '/contents/' + path, {
    method: 'PUT',
    token,
    body,
  });
}

async function readActiveTabMeta() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || tab.id == null) throw new Error('无法读取当前标签页');
  const title = tab.title || '';
  const url = tab.url || '';
  let description = '';
  try {
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => {
        const m = document.querySelector('meta[name="description"]') ||
          document.querySelector('meta[property="og:description"]');
        return m ? (m.getAttribute('content') || '') : '';
      },
    });
    description = result || '';
  } catch (e) {
    description = '';
  }
  return { title, url, description, tabId: tab.id };
}

function slugId(title, url) {
  // 仅 ASCII：监控 id / 文件名禁止进入中文等非 ASCII 字符
  let base = (title || url || 'page')
    .toLowerCase()
    .replace(/https?:\/\//g, '')
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
    .slice(0, 40);
  if (!base) base = 'page';
  return 'ext_' + base + '_' + Date.now().toString(36);
}

function appendMonitorYaml(existing, item) {
  // 不破坏原有注释：仅在文件末尾追加一段。
  const block = [
    '',
    '  # --- added by Alpha-Radar extension ---',
    '  - id: ' + item.id,
    '    name: ' + JSON.stringify(item.name),
    '    vendor: custom',
    '    url: ' + JSON.stringify(item.url),
    '    enabled: true',
    '    role: primary',
    '    fetch: http',
    '    extract: html_text',
  ];
  if (item.selector) block.push('    selector: ' + JSON.stringify(item.selector));
  if (item.keyword) block.push('    keyword: ' + JSON.stringify(item.keyword));
  block.push('    note: "added via browser extension"');
  block.push('');
  let text = existing || '';
  if (!/\nmonitors\s*:/.test(text) && !/^monitors\s*:/.test(text)) {
    // 极端情况：文件几乎为空时给出最小骨架
    if (!text.trim()) {
      text = 'version: 1\n\ndefaults: {}\n\nmonitors:\n';
    }
  }
  // 去重：已有同 id 则拒绝
  const idRe = new RegExp('^\\s*-\\s*id:\\s*' + item.id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '\\s*$', 'm');
  if (idRe.test(text)) {
    throw new Error('监控 id 已存在: ' + item.id);
  }
  if (!text.endsWith('\n')) text += '\n';
  return text + block.join('\n');
}

let pageMeta = { title: '', url: '', description: '' };

async function init() {
  try {
    pageMeta = await readActiveTabMeta();
    document.getElementById('pageInfo').textContent =
      (pageMeta.title || '(无标题)') + '\n' + (pageMeta.url || '');
    document.getElementById('monName').value = pageMeta.title || '';
  } catch (e) {
    document.getElementById('pageInfo').textContent = String(e.message || e);
  }
}

document.getElementById('btnBookmark').addEventListener('click', async () => {
  try {
    setStatus('写入 bookmarks.csv …');
    const settings = await getSettings();
    const [owner, repo] = settings.repo.split('/');
    const path = 'data/bookmarks.csv';
    const file = await getFile(owner, repo, path, settings.branch, settings.token);
    const header = 'title,url,description,note,tag,saved_at';
    let content = file.content || '';
    if (!content.trim()) content = header + '\n';
    else if (!content.endsWith('\n')) content += '\n';
    const now = new Date().toISOString();
    const row = [
      csvEscape(pageMeta.title),
      csvEscape(pageMeta.url),
      csvEscape(pageMeta.description),
      csvEscape(document.getElementById('note').value.trim()),
      csvEscape(document.getElementById('tag').value),
      csvEscape(now),
    ].join(',');
    content += row + '\n';
    await putFile(
      owner, repo, path, settings.branch, settings.token,
      content, file.sha,
      'chore(bookmarks): add via Alpha-Radar extension'
    );
    setStatus('已追加到 data/bookmarks.csv', true);
  } catch (e) {
    setStatus(String(e.message || e), false);
  }
});

document.getElementById('btnMonitor').addEventListener('click', async () => {
  try {
    setStatus('追加 monitors.yaml …');
    const settings = await getSettings();
    const [owner, repo] = settings.repo.split('/');
    const path = 'config/monitors.yaml';
    const file = await getFile(owner, repo, path, settings.branch, settings.token);
    if (!file.exists) throw new Error('仓库中不存在 config/monitors.yaml');
    const name = document.getElementById('monName').value.trim() || pageMeta.title || '未命名监控';
    const selector = document.getElementById('monSelector').value.trim();
    const keyword = document.getElementById('monKeyword').value.trim();
    const id = slugId(name, pageMeta.url);
    const next = appendMonitorYaml(file.content, {
      id, name, url: pageMeta.url, selector, keyword,
    });
    await putFile(
      owner, repo, path, settings.branch, settings.token,
      next, file.sha,
      'chore(monitors): add ' + id + ' via Alpha-Radar extension'
    );
    setStatus('已追加监控项 id=' + id, true);
  } catch (e) {
    setStatus(String(e.message || e), false);
  }
});

init();
