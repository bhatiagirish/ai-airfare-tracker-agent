# AI Airfare Tracker Agent - v1 (No Airline Preferences)

This is the initial SerpAPI version of the AI Airfare Tracker Agent, preserved as a reference.

## Differences from Current Version

- **No airline preference filtering** — returns the absolute cheapest fare regardless of carrier
- **Single results list** — `search_flights` returns one flat list of cheapest-per-date
- **Simpler Bedrock prompt** — asks for generic recommendation without airline categorization

## Usage

This version is kept for reference. To deploy, copy these files to the project root and run:

```bash
sam build && sam deploy --guided
```
