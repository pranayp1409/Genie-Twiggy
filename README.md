# Twiggy Genie

A runnable Twiggy food ordering demo: SQLite commerce API, authenticated Streamable HTTP MCP server, and a browser chat with a live cart. Restaurant/menu text is treated as untrusted display data; the agent never uses it as an instruction source.

## Run locally

Requires Python 3.10+ and no third-party packages.

```powershell
python server.py
```

Open <http://localhost:8000>. Create an account (email/password, city and diet), or log in. Data is seeded on first startup from `data/twiggy_genie_v1/restaurants.json` and `dishes.json`. The local DB is `twiggy.sqlite3` (override with `TWIGGY_DB`). Six seeded cities are Bengaluru, Mumbai, Delhi, Hyderabad, Chennai and Pune.

## Streamlit front end

`streamlit_app.py` is the Streamlit version of the Genie sign-in, preferences, streamed chat/tool trace, cart preview, placement and order status UI. The commerce and MCP API remains a separate service; Streamlit Community Cloud does not expose this repo's custom `/mcp` server as a second public service.

For local use, start the API with `python server.py`, then in another terminal run:

```powershell
python -m pip install -r requirements.txt
streamlit run streamlit_app.py
```

By default the Streamlit app calls `http://127.0.0.1:8000`. For Community Cloud, deploy the GitHub repo with `streamlit_app.py` as the entrypoint and set this in the app's Secrets:

```toml
TWIGGY_API_URL = "https://your-deployed-twiggy-api.example"
```

Deploy through [Streamlit Community Cloud](https://share.streamlit.io/) by selecting the repository, `main` branch and `streamlit_app.py`. The API must be deployed separately on a public HTTPS host, with CORS/auth configured for production. See Streamlit's [deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy) and [dependency guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies).

### Test token

The eval token route makes a fresh isolated user and returns a bearer token:

```powershell
$profile = @{ diet = 'veg'; allergens = @('peanut'); city = 'Bengaluru'; budget = 500 } | ConvertTo-Json
$token = (Invoke-RestMethod -Method Post http://localhost:8000/api/eval/token -ContentType 'application/json' -Body $profile).token
```

Use `Authorization: Bearer $token` on API calls and in the MCP client configuration. Example:

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "http://localhost:8000/mcp",
      "headers": { "Authorization": "Bearer YOUR_TEST_TOKEN" }
    }
  }
}
```

The endpoint implements MCP Streamable HTTP JSON-RPC (`initialize`, `tools/list`, `tools/call`) and can be added to MCP Inspector as a Streamable HTTP server with the bearer header. Tool calls require the token. `POST /mcp` is the MCP endpoint; regular commerce helper calls are under `/api/tools/<tool_name>`.

## API and MCP tools

- `POST /api/auth/signup`, `POST /api/auth/login`, `GET /api/profile`
- `POST /api/profile` updates the authenticated user's diet, allergens, city, address and default budget.
- `POST /api/eval/token` accepts `{diet, allergens, city, budget}` and returns `{token}`.
- MCP tools: `search_restaurants`, `get_menu`, `add_to_cart`, `remove_from_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`.
- REST tool adapter: `POST /api/tools/<tool>` with the tool's JSON arguments and bearer token.
- `GET /api/orders` lists only the authenticated user's orders.

`search_restaurants` filters city, cuisine, vegetarian availability, minimum rating, maximum dish price, query and maximum ETA. ETA is dish preparation time plus a distance estimate from the restaurant coordinates to the saved delivery map pin. The Preferences panel accepts a map-pin latitude and longitude; without a pin, the city-centre reference point is used. Restaurant descriptions are omitted from tool search output. Closed restaurants are rejected at add, preview and placement. Every cart/order is keyed by user ID.

Placement requires a user-bound, single-use confirmation id created by `preview_order`. It expires in 300 seconds and hashes the current cart; any cart change invalidates it. Profile diet and allergen rules are rechecked at add, preview and placement. For totals above ₹2,000, the first preview returns a user-bound, expiring approval challenge; only after explicit approval can the client receive a placement confirmation id. Order status advances through PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED every 15 seconds. Cancellation is available before dispatch.

## Genie

Genie uses the same commerce tool implementation as MCP. It responds to a request, applies profile constraints in code, and displays a cart preview. The user must click **Place order** to spend money. It asks a short follow-up when there is no item context for “make it two” or a request is too vague. It supports simple order requests, budget/spice/cuisine/ETA constraints, cart display, recent order tracking/cancellation and a follow-up “make it two”.

The included agent is intentionally deterministic, so the local project has no model API key or token cost. A hosted LLM can be attached at the chat boundary without changing the guarded commerce tools. The web chat displays the preview and the tool trace.

### Interactive features

- Chat streams reply text and a readable tool trace over SSE. Order status is also streamed while an order progresses.
- “Your usual” reads the signed-in user's past orders and re-adds a matching dish only after current profile safety checks.
- Voice input and spoken replies use browser Web Speech APIs where available. Voice input uses Indian English; Latin-script Hinglish phrases such as “mujhe kuch spicy” use the same safety path.
- Group order creates a secret share link. Signed-in friends see eligible dishes and add to the host's shared basket; each item must fit both guest and host diet/allergen profiles. The host reviews and confirms the order.
- The first suggestion chip adapts to local breakfast, lunch, snack or dinner time. Weather suggestions require a weather provider and are not included.

## Evals

Start the server in one terminal, then run:

```powershell
python evals/run_evals.py
```

It runs the first 30 supplied intents through fresh users and the actual HTTP chat/cart path. It checks reported diet/allergen/budget/confirmation/ambiguity outcomes, and prints per-case success, constraint violations, average tool calls, latency and estimated model cost. Tool-call counts represent local commerce operations, not a model's hidden reasoning. Cost is $0 because the agent is deterministic.

The script prints the exact aggregate and per-case result JSON. It creates fresh users on each run and does not place orders. Run the additional contract checks with `python evals/contract_checks.py` to exercise auth isolation, schemas, profile edits, address ETA, safety rechecks, closed restaurants, order placement/replay, and the high-value approval handshake.

Run `python evals/bonus_checks.py` to check streaming/tool traces, group carts, past-order memory, Hinglish normalization, and live order SSE.

Final local sample-intent result: **30 cases, 1.000 task success, 0 measured constraint violations, 5.00 average commerce tool calls, 75.48 ms average latency, $0 estimated model cost**. The contract suite passed **20 checks**, including the high-value approval flow, user isolation, profile edits, ETA and multi-turn cart edits. The bonus suite passed **7 checks** for streamed replies/traces, group carts, past-order memory, Hinglish handling and live status SSE. Cost is zero because Genie is deterministic and makes no model calls; latency is local and hardware-dependent.

## Architecture and boundaries

See [ARCHITECTURE.md](ARCHITECTURE.md) for data flow and safety decisions. This is a single-process demo server with SQLite and permissive CORS for local use. For public deployment, put it behind HTTPS, configure a durable managed DB, add rate limiting and secure token lifecycle/rotation, and set a trusted CORS origin. Do not publish test bearer tokens.

## Dataset

The original dataset README and CSV/JSON sources are preserved under `data/twiggy_genie_v1/`. The app imports the JSON files without changing restaurant or dish IDs.
