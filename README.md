# Repair Visit Calling Agent

An **outbound** calling system: the agent calls customers through Twilio to confirm, cancel or reschedule repair visits. Customers do not need to call in.

## Architecture

```
Agent 1: Call agent (places an outbound call through Twilio)
      |
Customer phone (answers, presses keys or speaks)
      |
Agent 2: Listening agent (gathers details, builds structured JSON)
      |                                   \
      | shared state and data              --> MongoDB (transcript, JSON, decisions)
      v
Agent 3: Scheduling agent (applies rules)
      |
PostgreSQL (visits, waitlist, final schedule)
```

## The three agents

| Agent | Job |
|---|---|
| Agent 1: Call | Places an outbound call to the customer about tomorrow's visit and takes the response: confirm, cancel or reschedule |
| Agent 2: Listen | Asks follow-up questions, extracts details into JSON and stores the call data in MongoDB |
| Agent 3: Schedule | Uses the state and data shared by Agent 2 to update the schedule in PostgreSQL |

## Databases

### PostgreSQL: structured data that must stay correct

| Table | Stores |
|---|---|
| `customers` | Name, phone, do-not-call flag |
| `technicians` | Name, specialty, active flag |
| `visits` | Repair visits: date, slot, appliance, problem, landmark, status |
| `waitlist` | Customers waiting for a slot |
| `call_responses` | Each call attempt, key pressed and outcome |
| `final_schedule` | Confirmed bookings |
| `scheduling_events` | Outcome applied for each call |

**Why PostgreSQL:** the data has a fixed structure and relationships, and bookings need transactions and constraints.

**No double booking:** `final_schedule` has `UNIQUE (technician_id, visit_date, time_slot)`, so the database rejects a second booking for the same technician slot.

### MongoDB: call data that varies

The `call_logs` collection stores the transcript, extracted JSON, agent decision, outcome and the `human_handoff` flag.

**Why MongoDB:** transcripts and AI output differ in length and shape from call to call, so flexible documents suit them better than fixed columns.

## Demo queries

Tomorrow's schedule by technician (PostgreSQL):

```sql
SELECT t.name AS technician, f.time_slot, c.name AS customer,
       v.appliance, f.status
FROM final_schedule f
JOIN technicians t ON t.technician_id = f.technician_id
JOIN customers c ON c.customer_id = f.customer_id
JOIN visits v ON v.visit_id = f.visit_id
WHERE f.visit_date = CURRENT_DATE + 1
  AND f.status <> 'cancelled'
ORDER BY t.name, f.time_slot;
```

One saved document, and cases sent to a human (MongoDB):

```javascript
db.call_logs.findOne({}, { _id: 0 })
db.call_logs.find({ human_handoff: true }).sort({ created_at: -1 })
```

## Safety and edge cases

- Burning smell, smoke or sparks: the caller gets safety instructions at once, without waiting for the AI model, and the case is marked for a human.
- "Do not call": the call ends and the request is recorded.

## Setup

    pip install -r requirements.txt

    # Copy to .env and fill in your values:
    GEMINI_API_KEY=your_gemini_api_key
    DATABASE_URL=postgresql://user:password@localhost:5432/voice_agent
    MONGODB_URI=mongodb://localhost:27017/voice_agent
    PUBLIC_BASE_URL=https://<your-ngrok-url>
    LANGSMITH_TRACING=true
    LANGSMITH_ENDPOINT=https://aws.api.smith.langchain.com
    LANGSMITH_API_KEY=your_langsmith_api_key
    LANGSMITH_PROJECT=voice-agent

    # 1. Start PostgreSQL (enable pgvector) and MongoDB
    CREATE EXTENSION IF NOT EXISTS vector;

    # 2. Start the FastAPI server
    uvicorn api:app_api --host 0.0.0.0 --port 8000 --reload

    # 3. Expose local server with ngrok (new terminal)
    ngrok http 8000

    # 4. Set Twilio Voice Webhook (HTTP POST) to:
    https://<your-ngrok-url>/voice/inbound

    # 5. Run automated tests (8 cases)
    python runtestcases.py

