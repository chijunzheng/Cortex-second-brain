# Cortex Second Brain - Monthly Cost Estimate

This document provides a detailed breakdown of estimated monthly costs for running the Cortex Second Brain system with AI enhancement.

## Usage Assumptions

Based on typical personal use (capturing thoughts throughout the day):

| Metric | Light Use | Moderate Use | Heavy Use |
|--------|-----------|--------------|-----------|
| Memories saved/day | 5 | 15 | 50 |
| Searches/day | 10 | 30 | 100 |
| Active days/month | 20 | 25 | 30 |
| **Total saves/month** | 100 | 375 | 1,500 |
| **Total searches/month** | 200 | 750 | 3,000 |

---

## Cost Breakdown by Service

### 1. Gemini 2.0 Flash (AI Enhancement)

Used for: Classifying input, extracting entities, generating summaries, inferring domain/priority

**Pricing:** $0.10 per 1M input tokens, $0.40 per 1M output tokens

**Estimation:**
- Average input: ~200 tokens (user text + enhancement prompt)
- Average output: ~150 tokens (structured JSON response)
- Each save = 1 Gemini call

| Usage Level | Saves/month | Input Tokens | Output Tokens | Cost |
|-------------|-------------|--------------|---------------|------|
| Light | 100 | 20,000 | 15,000 | $0.01 |
| Moderate | 375 | 75,000 | 56,250 | $0.03 |
| Heavy | 1,500 | 300,000 | 225,000 | $0.12 |

**Monthly Cost: $0.01 - $0.12**

---

### 2. Vertex AI Text Embeddings (text-embedding-004)

Used for: Generating 768-dimensional vectors for semantic search

**Pricing:** $0.000025 per 1,000 characters (or FREE via Gemini API)

**Estimation:**
- Average text length: 100 characters
- Generated for each save AND each search query

| Usage Level | Operations/month | Characters | Cost |
|-------------|------------------|------------|------|
| Light | 300 | 30,000 | $0.00075 |
| Moderate | 1,125 | 112,500 | $0.003 |
| Heavy | 4,500 | 450,000 | $0.01 |

**Monthly Cost: $0.00 - $0.01** (essentially free)

---

### 3. Cloud Firestore (Vector Database)

Used for: Storing memories with embeddings, vector similarity search

**Pricing:**
- Document writes: $0.18 per 100,000
- Document reads: $0.06 per 100,000
- Storage: $0.18 per GB/month
- **Free tier: 50K reads, 20K writes, 20K deletes per DAY**

**Estimation:**
- Each save = 1 write
- Each search = ~5-10 reads (vector search + results)
- Storage: ~2KB per memory (text + embedding + metadata)

| Usage Level | Writes/mo | Reads/mo | Storage | Cost |
|-------------|-----------|----------|---------|------|
| Light | 100 | 2,000 | 0.2 MB | FREE (within daily limits) |
| Moderate | 375 | 7,500 | 0.75 MB | FREE (within daily limits) |
| Heavy | 1,500 | 30,000 | 3 MB | FREE (within daily limits) |

**Monthly Cost: $0.00** (free tier covers personal use)

---

### 4. Cloud Run (Serverless Hosting)

Used for: Running the Flask application and ADK agent

**Pricing:**
- CPU: $0.00002400 per vCPU-second
- Memory: $0.00000250 per GiB-second
- Requests: $0.40 per million
- **Free tier: 180K vCPU-sec, 360K GiB-sec, 2M requests/month**

**Estimation:**
- Instance: 1 vCPU, 512 MiB memory
- Average request duration: 3 seconds (with AI enhancement)
- Requests = saves + searches + Telegram/Chat webhooks

| Usage Level | Requests/mo | vCPU-sec | GiB-sec | Cost |
|-------------|-------------|----------|---------|------|
| Light | 600 | 1,800 | 900 | FREE |
| Moderate | 2,250 | 6,750 | 3,375 | FREE |
| Heavy | 9,000 | 27,000 | 13,500 | FREE |

**Monthly Cost: $0.00** (free tier covers personal use)

---

### 5. Google Sheets API

Used for: Human-readable index and audit logs

**Pricing:** FREE (within quotas)
- Read requests: 300 per minute per project
- Write requests: 300 per minute per project

**Monthly Cost: $0.00**

---

### 6. Google Chat / Telegram

Used for: User interface

**Pricing:** FREE
- Google Chat API: No cost
- Telegram Bot API: No cost

**Monthly Cost: $0.00**

---

## Total Monthly Cost Summary

| Usage Level | Gemini | Embeddings | Firestore | Cloud Run | Sheets | **Total** |
|-------------|--------|------------|-----------|-----------|--------|-----------|
| **Light** (100 saves) | $0.01 | $0.00 | $0.00 | $0.00 | $0.00 | **$0.01** |
| **Moderate** (375 saves) | $0.03 | $0.00 | $0.00 | $0.00 | $0.00 | **$0.03** |
| **Heavy** (1,500 saves) | $0.12 | $0.01 | $0.00 | $0.00 | $0.00 | **$0.13** |

---

## Realistic Monthly Budget

For a typical personal user:

| Scenario | Monthly Cost |
|----------|--------------|
| **Casual use** (few notes/day) | **< $0.05** |
| **Daily journaling** (10-20 items/day) | **< $0.10** |
| **Power user** (50+ items/day) | **< $0.50** |
| **Team/Family** (multiple users) | **$1-5** |

---

## Cost Optimization Tips

1. **Use Gemini API directly** instead of Vertex AI for embeddings (completely free)
2. **Batch operations** when possible to reduce request overhead
3. **Set Cloud Run min-instances=0** to avoid idle costs
4. **Use Firestore's free tier** (50K reads/day is plenty for personal use)
5. **Cache embeddings** - don't regenerate for unchanged text

---

## When Costs Might Increase

Your costs could exceed these estimates if:

| Scenario | Impact |
|----------|--------|
| Storing images/PDFs | +$0.01-0.05/image for Vision API |
| Voice transcription | +$0.006/15 seconds for Speech-to-Text |
| Real-time sync/listeners | Firestore read costs for live updates |
| Multiple databases | Separate Firestore charges per database |
| High-frequency automation | More API calls = higher Gemini costs |

---

## Cost Comparison with Alternatives

| Service | Monthly Cost | Notes |
|---------|--------------|-------|
| **Cortex (this system)** | **$0.01 - $0.50** | Self-hosted, full control |
| Notion | $10-15 | Limited AI, no vector search |
| Obsidian + Sync | $8-16 | Local-first, limited AI |
| Mem.ai | $15-25 | AI-powered, hosted |
| Roam Research | $15 | Graph-based, no AI |
| Reflect | $10-15 | AI notes, limited features |

**Cortex is 10-100x cheaper** than commercial alternatives while offering more powerful AI features.

---

## Sources

- [Vertex AI Pricing](https://cloud.google.com/vertex-ai/generative-ai/pricing)
- [Gemini API Pricing](https://ai.google.dev/gemini-api/docs/pricing)
- [Firestore Pricing](https://cloud.google.com/firestore/pricing)
- [Cloud Run Pricing](https://cloud.google.com/run/pricing)

---

*Last updated: January 2026*
