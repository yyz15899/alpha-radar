'use strict';

async function load() {
  const data = await chrome.storage.local.get(['repo', 'branch', 'token']);
  document.getElementById('repo').value = data.repo || '';
  document.getElementById('branch').value = data.branch || 'main';
  document.getElementById('token').value = data.token || '';
}

document.getElementById('save').addEventListener('click', async () => {
  const repo = document.getElementById('repo').value.trim();
  const branch = document.getElementById('branch').value.trim() || 'main';
  const token = document.getElementById('token').value.trim();
  if (!repo.includes('/')) {
    document.getElementById('status').textContent = '请填写 owner/repo';
    return;
  }
  await chrome.storage.local.set({ repo, branch, token });
  document.getElementById('status').textContent = '已保存到本地（chrome.storage.local）';
});

load();
