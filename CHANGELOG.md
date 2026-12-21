# Changelog

## 5.3.0 - 2026-12-21
- Optimizer no longer rewrites READMEs that did not change, skips tiny READMEs, READMEs that another tool regenerates (or has overwritten after a merge) and caps README pull requests per run
- Another company's name (OpenAI, Claude, Google...) is only added as a topic when the README mentions it repeatedly; branding footers are ignored when reading a README
- Digests (weekly reports, optimizer runs, spikes) are posted as comments on one activity-log issue instead of opening a new issue each time; failures still open their own issue
- The static repositories page shows all tool repositories plus the 300 best-ranked generated ones (full list in repos.csv); the audit enforces a page size budget

## 5.2.0 - 2026-12-12
- Full project audit: fetch scheduling is now phase-locked so a full refresh no longer causes a burst of API calls every third day (peak load about 43% lower)
- README pull requests: GitHub's lazily computed mergeable flag is polled, so auto-merge works; conflicting pull requests are closed as stale and may be proposed again
- Privacy guard: generated text, caches and logs never repeat the name of a private repository; user-site and profile repositories are never optimized
- Providers that keep returning stub replies are benched for a week; old alert issues are closed automatically
- Pollinations now points its default alias at a closed GPT model, so it is used only when its live model list contains an open-weight model
- Stricter pre-publish audit (unique titles and descriptions, JSON-LD required fields, heading order), accessibility fixes, lint in CI and test coverage raised from 63% to above 80%

## 5.1.0 - 2026-11-20
- Host-root site: robots.txt, llms.txt, sitemap index and security.txt for the github.io domain, updated daily

## 5.0.0 - 2026-11-15
- AI optimizer: improves repository descriptions and topics and proposes README summaries by pull request
- Multi-provider router for open-weight models (keyless OVHcloud and Pollinations tiers, plus Groq, Cerebras, GitHub Models, OpenRouter, Hugging Face, Mistral, Cloudflare when keys exist) with cooldowns, daily budgets, caching, stub detection and automatic fallback to rules
- Safety: invalid parts are dropped, grounded topics, no links or hype, number checks, scored fact-check by a different model, junk-topic cleanup, README pull requests with auto-merge window and automatic rollback after a traffic drop
- Public optimizer page and dashboard tab with provider health and a full change log; fixed a rate-limit bug where the search budget was mistaken for the core budget

## 4.0.0 - 2026-11-15
- Faster first paint: scripts load deferred and static assets are versioned, so updates never serve stale files
- Installable web app with offline cache for the last loaded data
- Crawlable repositories index with descriptions, languages, stars and traffic
- Public status page with the history of collection runs, plus alerts for failed runs, traffic spikes and finished weekly reports (GitHub issues, optional Telegram) and a daily watchdog
- Command palette (Ctrl/Cmd+K), chart PNG download and accessible data tables
- Social preview images for weekly reports, previous/next report links, changelog, CITATION.cff and search-engine verification hooks

## 3.0.0 - 2026-11-15
- Fixed charts breaking after a theme change and the wrong tab after closing a repository dialog
- Statistics now end two days back because GitHub finalises days after 24-48 hours
- Fixed fetch scheduling: clones no longer make every repository active; a full refresh dropped from 1,072 to about 680 API calls and normal days use roughly 250-350
- Settings panel, shareable filter URLs, gainers and decliners, 7-day average, calendar heatmap
- Weekly reports with Atom feed, FAQ, two guides, open data page, CSV downloads and badge endpoints
- Pre-publish site audit, CI, pinned GitHub Actions and IndexNow notifications

## 2.0.0 - 2026-11-14
- Tabbed dashboard with repository detail view, compare, filters, pagination and CSV export
- Automatic profile links, insights, metadata audit and richer structured data
- Private repositories removed from collection and publication entirely

## 1.0.0 - 2026-11-14
- First release: daily collection of views, clones, referrers and stars with permanent history on GitHub Pages

