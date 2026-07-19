# AI Airfare Tracker Agent

A serverless AWS application that automatically monitors airline ticket prices via SerpAPI Google Flights, generates AI-powered travel insights using Amazon Bedrock, and delivers a daily HTML email report with the cheapest airfare opportunities.

## How It Works

1. **EventBridge Scheduler** triggers the Lambda function daily at 7:00 AM Eastern
2. **Lambda** retrieves the SerpAPI key from Secrets Manager
3. **Lambda** searches Google Flights for each departure date in the lookahead window
4. **Lambda** picks the absolute cheapest fare per date (any airline)
5. **Lambda** sends pricing data to Amazon Bedrock for an AI recommendation
6. **Lambda** composes and sends an HTML email report via SES

## Prerequisites

- **AWS CLI** configured with credentials
- **AWS SAM CLI** installed ([Installation Guide](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html))
- **Python 3.12** installed
- **SerpAPI account** — sign up at [serpapi.com](https://serpapi.com/) (free tier: 100 searches/month)
- **Amazon Bedrock** — request access to Amazon Nova Lite in the [Bedrock console](https://console.aws.amazon.com/bedrock/)
- **Amazon SES** — verify sender and recipient email addresses in the [SES console](https://console.aws.amazon.com/ses/)

## Setup

### 1. Create the SerpAPI secret in Secrets Manager

```bash
aws secretsmanager create-secret \
  --name airfare-tracker/serpapi \
  --secret-string '{"SERPAPI_API_KEY":"your-serpapi-api-key"}'
```

### 2. Build the application

```bash
cd v1/
sam build
```

### 3. Deploy (first time)

```bash
sam deploy --guided
```

You'll be prompted for:
- **Stack Name**: `ai-airfare-tracker`
- **AWS Region**: your preferred region (e.g., `us-east-2`)
- **SenderEmail**: your verified SES sender email
- **RecipientEmail**: your verified SES recipient email
- **Confirm changeset**: Yes
- **Allow SAM CLI IAM role creation**: Yes
- **Capabilities**: `CAPABILITY_NAMED_IAM`

### 4. Subsequent deployments

```bash
sam build && sam deploy
```

## Local Testing

Create an `env.json` file:

```json
{
  "AirfareTrackerFunction": {
    "SECRET_NAME": "airfare-tracker/serpapi",
    "SENDER_EMAIL": "your-email@example.com",
    "RECIPIENT_EMAIL": "your-email@example.com",
    "ORIGIN": "JFK",
    "DESTINATION": "DEL",
    "TRIP_TYPE": "ROUND_TRIP",
    "TRIP_DURATION_DAYS": "14",
    "LOOKAHEAD_DAYS": "3",
    "REQUEST_DELAY_SECONDS": "1.0",
    "ADULTS": "1",
    "TRAVEL_CLASS": "ECONOMY",
    "CURRENCY": "USD",
    "NON_STOP": "false",
    "BEDROCK_MODEL_ID": "amazon.nova-lite-v1:0",
    "LOG_LEVEL": "DEBUG"
  }
}
```

Then invoke:

```bash
sam local invoke AirfareTrackerFunction --event events/test_event.json --env-vars env.json
```

## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `SECRET_NAME` | `airfare-tracker/serpapi` | Secrets Manager secret name |
| `SENDER_EMAIL` | — | Verified SES sender email |
| `RECIPIENT_EMAIL` | — | Verified SES recipient email |
| `ORIGIN` | `JFK` | Departure airport IATA code |
| `DESTINATION` | `DEL` | Destination airport IATA code |
| `TRIP_TYPE` | `ROUND_TRIP` | `ROUND_TRIP` or `ONE_WAY` |
| `TRIP_DURATION_DAYS` | `14` | Return date offset (round-trip only) |
| `LOOKAHEAD_DAYS` | `3` | Number of departure dates to search |
| `REQUEST_DELAY_SECONDS` | `1.0` | Delay between API calls |
| `ADULTS` | `1` | Number of travelers |
| `TRAVEL_CLASS` | `ECONOMY` | Cabin class (ECONOMY, PREMIUM_ECONOMY, BUSINESS, FIRST) |
| `CURRENCY` | `USD` | Pricing currency |
| `NON_STOP` | `false` | Non-stop flights only |
| `BEDROCK_MODEL_ID` | `amazon.nova-lite-v1:0` | Bedrock model for AI recommendations |
| `LOG_LEVEL` | `INFO` | Logging level |

## Project Structure

```
v1/
├── template.yaml          # SAM template (Lambda, Scheduler, IAM)
├── src/
│   ├── AirfareAgent.py    # Lambda function code
│   └── requirements.txt   # Python dependencies
├── events/
│   └── test_event.json    # Sample test event
└── README.md              # This file
```

## Cost Estimate

| Service | Estimated Cost |
|---------|---------------|
| Lambda | ~$0.00 (free tier) |
| EventBridge Scheduler | Free |
| Secrets Manager | ~$0.40/month |
| SES | ~$0.00 (free from Lambda) |
| Bedrock (Nova Lite) | ~$0.01-0.03/day |
| CloudWatch Logs | ~$0.50/month |
| SerpAPI | Free tier: 100 searches/month |

**Total: ~$2-3/month** with free-tier SerpAPI

> **Note**: The default 3-day lookahead uses 3 searches/day (90/month), staying within the free tier. To use a 30-day lookahead (30 searches/day = 900/month), subscribe to a paid SerpAPI plan.

## Troubleshooting

| Issue | Solution |
|-------|----------|
| `Missing final '@domain'` from SES | Pass `--env-vars env.json` when testing locally |
| SerpAPI error response | Check API key validity and monthly search limit |
| `AccessDeniedException` for Bedrock | Request model access in the Bedrock console |
| Lambda timeout | Reduce `LOOKAHEAD_DAYS` or increase timeout in template.yaml |

## License

MIT
