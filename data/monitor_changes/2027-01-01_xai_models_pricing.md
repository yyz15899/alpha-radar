# 变更 Grok models & pricing

- id: xai_models_pricing
- url: https://docs.x.ai/docs/models.md
- old_hash: b69a3f11ad222badc53989954fdfee507b3f74ca5db8d572304c5653f8e48ede
- new_hash: 8151876e189b5398bd3f2444648f5e367483b999a5cedceb7ce1ca5eaf8f4b32
- at: 2026-12-31T22:58:31Z

## 摘要
Grok models & pricing 检测到实质变更。
新增片段:
  + | grok-5-beta (Beta) (< 256k prompt tokens) | 576k | $1.00 (list price $2.00) | $0.10 (list price $0.20) | $3.00 (list price $6.00) |
  + | grok-5-beta (Beta) (≥ 256k prompt tokens) | 576k | $2.00 (list price $4.00) | $0.20 (list price $0.40) | $6.00 (list price $12.00) |
  + *Grok 5 Beta (`grok-5-beta`): Promotional pricing: 50% off list price during the beta; discounted rates shown. API access is limited to selected enterprise team
  + Your choice depends on your use case. We have dedicated models and APIs for audio, image, and video capabilities. For text, reasoning, and code, use Grok 4.7 — 
消失片段:
  - Your choice depends on your use case. We have dedicated models and APIs for audio, image, and video capabilities. For everything else, including code, use Grok 

## Diff
```
新增片段:
  + | grok-5-beta (Beta) (< 256k prompt tokens) | 576k | $1.00 (list price $2.00) | $0.10 (list price $0.20) | $3.00 (list price $6.00) |
  + | grok-5-beta (Beta) (≥ 256k prompt tokens) | 576k | $2.00 (list price $4.00) | $0.20 (list price $0.40) | $6.00 (list price $12.00) |
  + *Grok 5 Beta (`grok-5-beta`): Promotional pricing: 50% off list price during the beta; discounted rates shown. API access is limited to selected enterprise team
  + Your choice depends on your use case. We have dedicated models and APIs for audio, image, and video capabilities. For text, reasoning, and code, use Grok 4.7 — 
消失片段:
  - Your choice depends on your use case. We have dedicated models and APIs for audio, image, and video capabilities. For everything else, including code, use Grok 
```
