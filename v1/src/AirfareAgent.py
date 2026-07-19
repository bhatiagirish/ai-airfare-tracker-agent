"""
AI Airfare Tracker Agent - Lambda Handler (v1 - No Airline Preferences)

Monitors airline ticket prices using the SerpAPI Google Flights engine, generates
AI-powered travel insights via Amazon Bedrock, and sends daily HTML email reports
through SES.
"""

import json
import logging
import os
import time
from datetime import date, timedelta

import boto3
from serpapi import GoogleSearch

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Map human-readable travel class to SerpAPI numeric value
TRAVEL_CLASS_MAP = {
    "ECONOMY": 1,
    "PREMIUM_ECONOMY": 2,
    "BUSINESS": 3,
    "FIRST": 4,
}


def get_config():
    """Load configuration from environment variables with sensible defaults."""
    return {
        "secret_name": os.environ["SECRET_NAME"],
        "sender_email": os.environ["SENDER_EMAIL"],
        "recipient_email": os.environ["RECIPIENT_EMAIL"],
        "origin": os.environ.get("ORIGIN", "JFK"),
        "destination": os.environ.get("DESTINATION", "DEL"),
        "trip_type": os.environ.get("TRIP_TYPE", "ROUND_TRIP"),
        "trip_duration_days": int(os.environ.get("TRIP_DURATION_DAYS", "14")),
        "lookahead_days": int(os.environ.get("LOOKAHEAD_DAYS", "30")),
        "request_delay": float(os.environ.get("REQUEST_DELAY_SECONDS", "1.0")),
        "adults": int(os.environ.get("ADULTS", "1")),
        "travel_class": os.environ.get("TRAVEL_CLASS", "ECONOMY"),
        "currency": os.environ.get("CURRENCY", "USD"),
        "non_stop": os.environ.get("NON_STOP", "false").lower() == "true",
        "bedrock_model_id": os.environ.get(
            "BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0"
        ),
        "log_level": os.environ.get("LOG_LEVEL", "INFO"),
    }


# ---------------------------------------------------------------------------
# Secrets Manager
# ---------------------------------------------------------------------------

def get_serpapi_key(secret_name: str) -> str:
    """Retrieve SerpAPI key from AWS Secrets Manager."""
    client = boto3.client("secretsmanager")
    response = client.get_secret_value(SecretId=secret_name)
    secret = json.loads(response["SecretString"])
    return secret["SERPAPI_API_KEY"]


# ---------------------------------------------------------------------------
# Date Generation
# ---------------------------------------------------------------------------

def generate_departure_dates(lookahead_days: int) -> list[date]:
    """Generate a list of departure dates starting from tomorrow."""
    tomorrow = date.today() + timedelta(days=1)
    return [tomorrow + timedelta(days=i) for i in range(lookahead_days)]


# ---------------------------------------------------------------------------
# SerpAPI Google Flights Search
# ---------------------------------------------------------------------------

def search_flights(config: dict, api_key: str, logger: logging.Logger) -> list[dict]:
    """
    Query SerpAPI Google Flights for each departure date.
    Returns a list of flight result dicts with pricing information.
    """
    departure_dates = generate_departure_dates(config["lookahead_days"])
    results = []

    travel_class_num = TRAVEL_CLASS_MAP.get(config["travel_class"], 1)
    trip_type_num = 1 if config["trip_type"] == "ROUND_TRIP" else 2

    for dep_date in departure_dates:
        try:
            params = {
                "engine": "google_flights",
                "departure_id": config["origin"],
                "arrival_id": config["destination"],
                "outbound_date": dep_date.isoformat(),
                "adults": config["adults"],
                "travel_class": travel_class_num,
                "currency": config["currency"],
                "type": trip_type_num,
                "api_key": api_key,
                "hl": "en",
            }

            if config["non_stop"]:
                params["stops"] = 1  # 1 = non-stop only

            if config["trip_type"] == "ROUND_TRIP":
                return_date = dep_date + timedelta(days=config["trip_duration_days"])
                params["return_date"] = return_date.isoformat()

            logger.info(f"Searching flights for {dep_date.isoformat()}...")
            search = GoogleSearch(params)
            response = search.get_dict()

            # Check for errors in response
            if "error" in response:
                logger.warning(
                    f"  SerpAPI error for {dep_date.isoformat()}: {response['error']}"
                )
                time.sleep(config["request_delay"])
                continue

            # Collect all flights from best_flights and other_flights
            all_flights = response.get("best_flights", []) + response.get(
                "other_flights", []
            )

            if all_flights:
                # Find cheapest flight by price
                cheapest = min(all_flights, key=lambda x: x.get("price", float("inf")))
                result = parse_flight_offer(cheapest, dep_date, config)
                results.append(result)
                logger.info(
                    f"  Found {len(all_flights)} offers. "
                    f"Cheapest: {config['currency']} {result['price']}"
                )
            else:
                logger.info(f"  No flights found for {dep_date.isoformat()}")

        except Exception as e:
            logger.error(f"  Unexpected error for {dep_date.isoformat()}: {e}")

        time.sleep(config["request_delay"])

    return results


def parse_flight_offer(offer: dict, dep_date: date, config: dict) -> dict:
    """Parse a single SerpAPI flight offer into a simplified dict."""
    price = offer.get("price", 0)
    flights = offer.get("flights", [])

    # Extract airline from the first flight segment
    airline = "N/A"
    if flights:
        airline = flights[0].get("airline", "N/A")

    # Number of stops = number of layovers (or segments - 1)
    layovers = offer.get("layovers", [])
    stops = len(layovers)

    # Total duration in minutes
    total_duration = offer.get("total_duration", 0)

    # Return date
    return_date = None
    if config["trip_type"] == "ROUND_TRIP":
        return_date = (dep_date + timedelta(days=config["trip_duration_days"])).isoformat()

    return {
        "departure_date": dep_date.isoformat(),
        "return_date": return_date,
        "airline": airline,
        "stops": stops,
        "price": price,
        "currency": config["currency"],
        "total_duration_minutes": total_duration,
    }


# ---------------------------------------------------------------------------
# Price Analysis
# ---------------------------------------------------------------------------

def analyze_prices(results: list[dict]) -> dict:
    """Calculate price statistics from flight results."""
    if not results:
        return {
            "lowest_fare": 0,
            "highest_fare": 0,
            "average_fare": 0,
            "cheapest_result": None,
        }

    prices = [r["price"] for r in results]
    cheapest_result = min(results, key=lambda x: x["price"])

    return {
        "lowest_fare": min(prices),
        "highest_fare": max(prices),
        "average_fare": round(sum(prices) / len(prices), 2),
        "cheapest_result": cheapest_result,
    }


# ---------------------------------------------------------------------------
# Amazon Bedrock - AI Recommendation
# ---------------------------------------------------------------------------

def get_ai_recommendation(config: dict, analysis: dict, results: list[dict], logger: logging.Logger) -> str:
    """
    Send pricing data to Amazon Bedrock and receive an AI travel recommendation.
    Falls back to a deterministic recommendation if Bedrock is unavailable.
    """
    if not results:
        return generate_fallback_recommendation(analysis, config)

    prompt = build_bedrock_prompt(config, analysis, results)

    try:
        bedrock = boto3.client("bedrock-runtime")

        body = json.dumps({
            "schemaVersion": "messages-v1",
            "messages": [
                {
                    "role": "user",
                    "content": [{"text": prompt}],
                }
            ],
            "inferenceConfig": {
                "maxTokens": 300,
            },
        })

        response = bedrock.invoke_model(
            modelId=config["bedrock_model_id"],
            contentType="application/json",
            accept="application/json",
            body=body,
        )

        response_body = json.loads(response["body"].read())
        recommendation = response_body["output"]["message"]["content"][0]["text"]
        logger.info("Bedrock recommendation received successfully")
        return recommendation

    except Exception as e:
        logger.warning(f"Bedrock unavailable, using fallback: {e}")
        return generate_fallback_recommendation(analysis, config)


def build_bedrock_prompt(config: dict, analysis: dict, results: list[dict]) -> str:
    """Build the prompt for Amazon Bedrock."""
    cheapest = analysis["cheapest_result"]
    trip_info = f"{config['origin']} to {config['destination']}"

    if config["trip_type"] == "ROUND_TRIP":
        trip_info += f" (Round Trip, {config['trip_duration_days']} days)"
    else:
        trip_info += " (One Way)"

    return f"""You are an expert travel advisor analyzing airfare data.

Route: {trip_info}
Cabin: {config['travel_class']}
Currency: {config['currency']}
Dates Searched: {len(results)} departure dates

Price Summary:
- Lowest Fare: {config['currency']} {analysis['lowest_fare']:.2f}
- Highest Fare: {config['currency']} {analysis['highest_fare']:.2f}
- Average Fare: {config['currency']} {analysis['average_fare']:.2f}
- Cheapest Departure: {cheapest['departure_date']}
- Cheapest Return: {cheapest.get('return_date', 'N/A')}
- Cheapest Airline: {cheapest['airline']}
- Cheapest Stops: {cheapest['stops']}

Based on this data, provide a concise recommendation (approximately 150 words) that answers:
1. What is the cheapest itinerary?
2. What is the average airfare?
3. Are current prices LOW, AVERAGE, or HIGH?
4. Should the traveler: BOOK NOW, CONTINUE MONITORING, or LIMITED DATA?
5. Provide a brief explanation for your recommendation.

Be specific with dates and prices. Be actionable."""


def generate_fallback_recommendation(analysis: dict, config: dict) -> str:
    """Generate a deterministic fallback recommendation when Bedrock is unavailable."""
    if not analysis["cheapest_result"]:
        return (
            "LIMITED DATA: Unable to retrieve sufficient flight data for analysis. "
            "Please check your search parameters and try again. "
            "The SerpAPI service may be experiencing issues or no flights match your criteria."
        )

    cheapest = analysis["cheapest_result"]
    avg = analysis["average_fare"]
    low = analysis["lowest_fare"]

    # Simple heuristic for price assessment
    if low < avg * 0.8:
        level = "LOW"
        action = "BOOK NOW"
        explanation = (
            f"The lowest fare of {config['currency']} {low:.2f} is significantly below "
            f"the average of {config['currency']} {avg:.2f}, suggesting a good deal."
        )
    elif low > avg * 1.1:
        level = "HIGH"
        action = "CONTINUE MONITORING"
        explanation = (
            f"Prices appear elevated. The average fare is {config['currency']} {avg:.2f}. "
            "Consider monitoring for potential price drops."
        )
    else:
        level = "AVERAGE"
        action = "CONTINUE MONITORING"
        explanation = (
            f"Prices are in the typical range with an average of {config['currency']} {avg:.2f}. "
            "No urgency to book but prices are reasonable."
        )

    return (
        f"AI RECOMMENDATION (Fallback): Price Level: {level} | Action: {action}\n\n"
        f"Cheapest itinerary: {config['origin']} → {config['destination']} on "
        f"{cheapest['departure_date']}"
        f"{' returning ' + cheapest['return_date'] if cheapest.get('return_date') else ''}, "
        f"{cheapest['airline']}, {cheapest['stops']} stop(s), "
        f"{config['currency']} {cheapest['price']:.2f}.\n\n"
        f"{explanation}"
    )


# ---------------------------------------------------------------------------
# HTML Email Generation
# ---------------------------------------------------------------------------

def generate_html_email(config: dict, analysis: dict, results: list[dict], recommendation: str) -> str:
    """Generate a responsive HTML email with flight results and AI recommendation."""
    scan_date = date.today().isoformat()
    trip_duration_display = (
        f"{config['trip_duration_days']} days" if config["trip_type"] == "ROUND_TRIP" else "N/A"
    )

    # Build flight rows
    flight_rows = ""
    for r in results:
        is_cheapest = r == analysis.get("cheapest_result")
        row_style = "background-color: #d4edda;" if is_cheapest else ""
        highlight = " ⭐" if is_cheapest else ""

        return_date_display = r.get("return_date", "—") or "—"
        stops_display = "Non-stop" if r["stops"] == 0 else f"{r['stops']} stop(s)"

        flight_rows += f"""
        <tr style="{row_style}">
            <td style="padding: 10px; border-bottom: 1px solid #eee;">{r['departure_date']}</td>
            <td style="padding: 10px; border-bottom: 1px solid #eee;">{return_date_display}</td>
            <td style="padding: 10px; border-bottom: 1px solid #eee;">{r['airline']}</td>
            <td style="padding: 10px; border-bottom: 1px solid #eee;">{stops_display}</td>
            <td style="padding: 10px; border-bottom: 1px solid #eee; font-weight: bold;">
                {config['currency']} {r['price']:.2f}{highlight}
            </td>
        </tr>"""

    recommendation_html = recommendation.replace("\n", "<br>")

    html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>AI Airfare Tracker Report</title>
</head>
<body style="margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; background-color: #f5f5f5;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width: 700px; margin: 0 auto; background-color: #ffffff;">
        <!-- Header -->
        <tr>
            <td style="background: linear-gradient(135deg, #1a237e, #283593); padding: 30px; text-align: center;">
                <h1 style="color: #ffffff; margin: 0; font-size: 24px;">✈️ AI Airfare Tracker</h1>
                <p style="color: #c5cae9; margin: 8px 0 0 0; font-size: 14px;">Daily Flight Price Report</p>
            </td>
        </tr>

        <!-- Summary -->
        <tr>
            <td style="padding: 25px;">
                <h2 style="color: #1a237e; margin: 0 0 15px 0; font-size: 18px;">📊 Summary</h2>
                <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #f8f9fa; border-radius: 8px; padding: 15px;">
                    <tr>
                        <td style="padding: 8px 15px;"><strong>Route:</strong></td>
                        <td style="padding: 8px 15px;">{config['origin']} → {config['destination']}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px 15px;"><strong>Scan Date:</strong></td>
                        <td style="padding: 8px 15px;">{scan_date}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px 15px;"><strong>Trip Type:</strong></td>
                        <td style="padding: 8px 15px;">{config['trip_type'].replace('_', ' ').title()}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px 15px;"><strong>Trip Duration:</strong></td>
                        <td style="padding: 8px 15px;">{trip_duration_display}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px 15px;"><strong>Lowest Fare:</strong></td>
                        <td style="padding: 8px 15px; color: #2e7d32; font-weight: bold;">{config['currency']} {analysis['lowest_fare']:.2f}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px 15px;"><strong>Highest Fare:</strong></td>
                        <td style="padding: 8px 15px; color: #c62828;">{config['currency']} {analysis['highest_fare']:.2f}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px 15px;"><strong>Average Fare:</strong></td>
                        <td style="padding: 8px 15px;">{config['currency']} {analysis['average_fare']:.2f}</td>
                    </tr>
                </table>
            </td>
        </tr>

        <!-- AI Recommendation -->
        <tr>
            <td style="padding: 0 25px 25px 25px;">
                <h2 style="color: #1a237e; margin: 0 0 15px 0; font-size: 18px;">🤖 AI Recommendation</h2>
                <div style="background-color: #e8eaf6; border-left: 4px solid #3f51b5; padding: 15px; border-radius: 4px;">
                    <p style="margin: 0; line-height: 1.6; color: #333;">{recommendation_html}</p>
                </div>
            </td>
        </tr>

        <!-- Flight Results -->
        <tr>
            <td style="padding: 0 25px 25px 25px;">
                <h2 style="color: #1a237e; margin: 0 0 15px 0; font-size: 18px;">🛫 Flight Results</h2>
                <div style="overflow-x: auto;">
                    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse: collapse; font-size: 14px;">
                        <thead>
                            <tr style="background-color: #e8eaf6;">
                                <th style="padding: 12px 10px; text-align: left; border-bottom: 2px solid #3f51b5;">Departure</th>
                                <th style="padding: 12px 10px; text-align: left; border-bottom: 2px solid #3f51b5;">Return</th>
                                <th style="padding: 12px 10px; text-align: left; border-bottom: 2px solid #3f51b5;">Airline</th>
                                <th style="padding: 12px 10px; text-align: left; border-bottom: 2px solid #3f51b5;">Stops</th>
                                <th style="padding: 12px 10px; text-align: left; border-bottom: 2px solid #3f51b5;">Price</th>
                            </tr>
                        </thead>
                        <tbody>
                            {flight_rows}
                        </tbody>
                    </table>
                </div>
                <p style="font-size: 12px; color: #666; margin-top: 10px;">⭐ = Cheapest itinerary (highlighted in green)</p>
            </td>
        </tr>

        <!-- Footer -->
        <tr>
            <td style="background-color: #f5f5f5; padding: 20px; text-align: center; border-top: 1px solid #eee;">
                <p style="margin: 0; font-size: 12px; color: #999;">
                    Generated by AI Airfare Tracker Agent | Powered by Amazon Bedrock & SerpAPI Google Flights
                </p>
            </td>
        </tr>
    </table>
</body>
</html>"""

    return html


def generate_plain_text_email(config: dict, analysis: dict, results: list[dict], recommendation: str) -> str:
    """Generate a plain-text version of the email."""
    scan_date = date.today().isoformat()
    trip_duration_display = (
        f"{config['trip_duration_days']} days" if config["trip_type"] == "ROUND_TRIP" else "N/A"
    )

    lines = [
        "=" * 50,
        "AI AIRFARE TRACKER - Daily Report",
        "=" * 50,
        "",
        "SUMMARY",
        "-" * 30,
        f"Route: {config['origin']} → {config['destination']}",
        f"Scan Date: {scan_date}",
        f"Trip Type: {config['trip_type'].replace('_', ' ').title()}",
        f"Trip Duration: {trip_duration_display}",
        f"Lowest Fare: {config['currency']} {analysis['lowest_fare']:.2f}",
        f"Highest Fare: {config['currency']} {analysis['highest_fare']:.2f}",
        f"Average Fare: {config['currency']} {analysis['average_fare']:.2f}",
        "",
        "AI RECOMMENDATION",
        "-" * 30,
        recommendation,
        "",
        "FLIGHT RESULTS",
        "-" * 30,
    ]

    for r in results:
        cheapest_marker = " ⭐ CHEAPEST" if r == analysis.get("cheapest_result") else ""
        return_info = f" | Return: {r['return_date']}" if r.get("return_date") else ""
        stops_display = "Non-stop" if r["stops"] == 0 else f"{r['stops']} stop(s)"
        lines.append(
            f"  {r['departure_date']}{return_info} | {r['airline']} | "
            f"{stops_display} | {config['currency']} {r['price']:.2f}{cheapest_marker}"
        )

    lines.extend([
        "",
        "=" * 50,
        "Generated by AI Airfare Tracker Agent",
        "Powered by Amazon Bedrock & SerpAPI Google Flights",
    ])

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Amazon SES - Send Email
# ---------------------------------------------------------------------------

def send_email(config: dict, html_body: str, text_body: str, logger: logging.Logger):
    """Send the airfare report email using Amazon SES."""
    ses = boto3.client("ses")

    subject = (
        f"✈️ Airfare Report: {config['origin']} → {config['destination']} | "
        f"{date.today().isoformat()}"
    )

    ses.send_email(
        Source=config["sender_email"],
        Destination={"ToAddresses": [config["recipient_email"]]},
        Message={
            "Subject": {"Data": subject, "Charset": "UTF-8"},
            "Body": {
                "Html": {"Data": html_body, "Charset": "UTF-8"},
                "Text": {"Data": text_body, "Charset": "UTF-8"},
            },
        },
    )

    logger.info(f"Email sent successfully to {config['recipient_email']}")


# ---------------------------------------------------------------------------
# Lambda Handler
# ---------------------------------------------------------------------------

def lambda_handler(event, context):
    """Main Lambda handler - orchestrates the airfare tracking workflow."""
    config = get_config()

    # Configure logging
    logger = logging.getLogger("airfare_tracker")
    logger.setLevel(getattr(logging, config["log_level"]))

    # Clear any existing handlers (Lambda reuses containers)
    if logger.handlers:
        logger.handlers.clear()

    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(handler)

    logger.info("=" * 50)
    logger.info("AI Airfare Tracker Agent - Starting")
    logger.info("=" * 50)
    logger.info(f"Route: {config['origin']} → {config['destination']}")
    logger.info(f"Trip Type: {config['trip_type']}")
    logger.info(f"Lookahead: {config['lookahead_days']} days")

    try:
        # Step 1: Get SerpAPI key
        logger.info("Retrieving SerpAPI key from Secrets Manager...")
        api_key = get_serpapi_key(config["secret_name"])
        logger.info("API key retrieved successfully")

        # Step 2: Search flights
        logger.info("Starting flight search via SerpAPI Google Flights...")
        results = search_flights(config, api_key, logger)
        logger.info(f"Flight search complete. Found prices for {len(results)} dates.")

        # Step 3: Analyze prices
        analysis = analyze_prices(results)
        if analysis["cheapest_result"]:
            logger.info(
                f"Best fare: {config['currency']} {analysis['lowest_fare']:.2f} "
                f"on {analysis['cheapest_result']['departure_date']}"
            )

        # Step 4: Get AI recommendation
        logger.info("Requesting AI recommendation from Bedrock...")
        recommendation = get_ai_recommendation(config, analysis, results, logger)

        # Step 5: Generate email
        logger.info("Generating email...")
        html_body = generate_html_email(config, analysis, results, recommendation)
        text_body = generate_plain_text_email(config, analysis, results, recommendation)

        # Step 6: Send email
        logger.info("Sending email via SES...")
        send_email(config, html_body, text_body, logger)

        logger.info("=" * 50)
        logger.info("AI Airfare Tracker Agent - Complete")
        logger.info("=" * 50)

        return {
            "statusCode": 200,
            "body": json.dumps({
                "message": "Airfare report sent successfully",
                "flights_found": len(results),
                "lowest_fare": analysis["lowest_fare"],
                "highest_fare": analysis["highest_fare"],
                "average_fare": analysis["average_fare"],
            }),
        }

    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        raise
