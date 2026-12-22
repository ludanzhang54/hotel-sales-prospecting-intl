# H06 — International Hotel Sales Prospecting

**An AI Skill for hotel sales teams to identify nearby corporate accounts and other potential business customers, prioritise visits, and prepare for sales calls.**

**Version 3.3.7 · MIT License**

## What it does

Starting with a hotel name, the Skill guides a research-capable AI agent to:

- Verify the hotel's location and discover nearby business premises using locally appropriate public sources.
- Investigate actual operating addresses, industries, business contact channels and potential accommodation or meeting demand.
- Prioritise prospects as A, B or C and explain why they may be worth visiting.
- Deliver an English Excel prospect list with sources, limitations and exclusions, and a Word visit guide with priority visits, building groups and questions to ask.
- Validate the current run's evidence and deliverables, rather than substituting old test results for completed research.

Designed for hotel sales managers, directors of sales, commercial teams and hotel operators, including multi-property teams. It supports corporate accounts, travel agencies and groups, meetings and exhibitions, weddings, and chambers and associations.

The international edition covers properties outside mainland China, including Hong Kong, Macau and Taiwan. It includes country-specific source guidance for 18 markets. This is a separate Skill from the mainland China edition.

## Quick start

1. Download the repository as a ZIP and extract the complete repository folder, or clone the repository.
2. Give the complete folder to a research-capable AI agent that can read local files, run Python and access permitted public web sources. Ask it to follow [SKILL.md](SKILL.md) and its linked references. Where the platform supports installing local Skills, use that platform's Skill import mechanism.
3. In the Skill directory, install the Python dependencies if needed:

   ```bash
   python -m pip install -r requirements.txt
   ```

4. Start a run with a prompt such as:

   > Use H06 International Hotel Sales Prospecting for Grand Example Hotel, Singapore. Find corporate accounts within 1 km and deliver the Excel prospect list and Word visit guide.

   The hotel name is the only normally required input. You can specify a radius, search band, customer type or smaller candidate/deep-check limits. Grand Example Hotel is fictional; use your own hotel's name for live research.

Defaults: corporate accounts, within 1 km straight-line distance, up to 200 nearest eligible premises and up to 100 deep-checked premises per run. These are workflow limits, not guaranteed lead counts.

Python handles structured input, evidence checks, ranking, file delivery and current-run validation. The AI agent performs the permitted web research; the scripts alone do not discover and verify all prospects. See [technical CLI workflow](docs/CLI.md).

## Example output

The sample was generated offline by the packaged pipeline using **fictional data only**: three mock candidates, one selected and deep-checked. It passed structural acceptance for this synthetic fixture. It is not a real hotel, business directory, market study or booking forecast.

- [Sample Excel prospect list](examples/sample_output/sample_prospects.xlsx) — Overview, Prospects, Evidence and Excluded sheets.
- [Sample Word visit guide](examples/sample_output/sample_visit_guide.docx) — Priority visits, individual contact routes, building grouping and meeting questions.

![Preview of the synthetic Excel and Word output](examples/sample_output/preview.png)

Reproduce the offline example without web access (choose a new output directory):

```bash
python examples/run_demo.py --output demo_output
```

## Sources and responsible use

The [country source profiles](references/country-sources.md) guide source selection. Prefer official company websites, lawful public registries, permitted building and tenant directories, associations and dated public business announcements. Source availability varies by market.

- No new paid API, subscription or login is required by the basic workflow; the AI platform itself may have its own usage limits or costs.
- Use Google Maps only for permitted interactive orientation and verification, not automated extraction or bulk export. No private endpoints or scraping of login-gated platforms.
- Respect provider reuse terms, applicable privacy and marketing rules. Use public business contacts, never guessed private contacts. No automated outreach.
- Treat unsupported fields as unknown. Before a visit, check the operating address and public contact details independently.
- COMPLETE means the required steps for the defined scope and caps were completed; it does not mean an exhaustive census or guaranteed accurate source claims. PARTIAL and FAILED runs must be labelled accordingly.
- Ratings and demand evidence are prospecting aids, not predictions or promises of bookings, room nights or revenue.

## Project structure

| Path | Purpose |
| --- | --- |
| [SKILL.md](SKILL.md) | AI operating instructions |
| [references/](references/) | Market sources, research workflow and evidence/delivery schemas |
| [scripts/](scripts/) | Pipeline, evidence write-back, Excel/Word generation and validator |
| [tests/](tests/) | Regression and validation tests |
| [examples/](examples/) | Offline fictional example and outputs |
| [docs/CLI.md](docs/CLI.md) | Technical command-line usage |

Actual research belongs in private local run folders. Do not publish real prospect data, credentials or internal hotel records.

## Contributing

Use GitHub Issues to report a reproducible defect or suggest an improvement. Pull requests are welcome; add a small synthetic test for changed behaviour and explain the relevant source permissions when proposing a data source. Never submit real client or prospect records, confidential material or credentials.

## About Oriental Horizon Hospitality

Oriental Horizon Hospitality helps hotels grow their business through practical AI solutions and commercial expertise.

We support independent hotels, branded properties and hotel groups through four core services:

- **AI Tools & Solutions** — Practical AI tools for sales, marketing, demand intelligence, distribution and commercial performance.
- **AI Training** — Hands-on training tailored to real hotel business scenarios.
- **Hands-on Coaching** — Ongoing performance monitoring, AI-powered business reports and implementation support.
- **Hotel Business Consulting** — Commercial diagnostics, strategy and actionable recommendations.

We also develop and share free, open-source AI Skills on GitHub to make AI more accessible to hospitality professionals worldwide.

We welcome hotel operators, owners and teams interested in discussing their business challenges. Contact us for a free initial consultation.

## Contact

- Website: [orientalhorizon.com.cn/en/](https://orientalhorizon.com.cn/en/)
- LinkedIn: [Ludan Zhang](https://www.linkedin.com/in/ludan-zhang54/)
- X: [@HotelAI_Ludan](https://x.com/HotelAI_Ludan)
- Email: [ludanzhang54@gmail.com](mailto:ludanzhang54@gmail.com)
- WeChat: Oriental_Horizon
- WhatsApp: +65 86796635
- Podcast: Search for 《张小姐看酒店生意》 on podcast platforms (Chinese).

## License and acknowledgements

[MIT License](LICENSE). Adapted from hyc-sales-prospector (MIT-0, original listing), BigLead (kobenfang, MIT) and closer-skill (Jake Schincariol, MIT). The original upstream MIT notices are retained in [licenses/](licenses/). Public-source data and third-party services remain subject to their own terms.
