"""Streamlit front end for the separately hosted Twiggy Commerce/MCP API."""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Iterator

import streamlit as st

st.set_page_config(page_title="Twiggy Genie", page_icon="✦", layout="wide")

CITY_OPTIONS = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
DIETS = {"Vegetarian": "veg", "Jain": "jain", "Eggetarian": "eggetarian", "Non vegetarian": "nonveg"}
TOOL_LABELS = {
    "view_cart": "Viewed cart", "search_restaurants": "Searched restaurants", "get_menu": "Opened menu",
    "add_to_cart": "Added to cart", "remove_from_cart": "Removed item", "preview_order": "Prepared order preview",
    "place_order": "Placed order", "track_order": "Tracked order", "cancel_order": "Cancelled order",
}


def api_base() -> str:
    configured = os.getenv("TWIGGY_API_URL", "")
    try:
        configured = st.secrets.get("TWIGGY_API_URL", configured)
    except Exception:
        pass
    return str(configured or "http://127.0.0.1:8000").rstrip("/")


def api(path: str, payload: dict | None = None, token: str | None = None, method: str | None = None) -> dict:
    verb = method or ("POST" if payload is not None else "GET")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(api_base() + path, data=body, headers=headers, method=verb)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read()).get("error", f"API returned {exc.code}")
        except Exception:
            detail = f"API returned {exc.code}"
        raise RuntimeError(str(detail)) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"Twiggy API is unavailable at {api_base()}. Start it locally or set TWIGGY_API_URL.") from exc
    return json.loads(raw) if raw else {}


def init_state() -> None:
    defaults = {"token": None, "profile": None, "messages": [], "confirmation_id": None, "pending_order": None}
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def login_view() -> None:
    left, right = st.columns([1.1, 0.9], gap="large", vertical_alignment="center")
    with left:
        st.markdown("# Good food.  \n## Good mood. Sorted.")
        st.write("Tell Genie what you’re craving. It’ll find a meal that fits your preferences and show the basket before you order.")
        st.info("Your diet and allergy preferences are checked by the commerce API before an item can be added.")
    with right:
        st.title("Twiggy Genie")
        mode = st.segmented_control("Account", ["Log in", "Create account"], default="Log in", key="account_mode")
        with st.form("account_form"):
            email = st.text_input("Email", autocomplete="email")
            password = st.text_input("Password", type="password", autocomplete="current-password")
            details: dict = {}
            if mode == "Create account":
                label = st.selectbox("Diet", list(DIETS))
                city = st.selectbox("City", CITY_OPTIONS)
                allergens = st.text_input("Allergens to avoid", placeholder="peanut, dairy")
                address = st.text_input("Delivery address")
                budget = st.number_input("Default budget (₹)", min_value=1, value=500, step=50)
                details = {"diet": DIETS[label], "city": city, "allergens": [x.strip().lower() for x in allergens.split(",") if x.strip()], "address": address, "budget": budget}
            submit = st.form_submit_button("Continue", type="primary", width="stretch")
        if submit:
            try:
                path = "/api/auth/signup" if mode == "Create account" else "/api/auth/login"
                result = api(path, {"email": email, "password": password, **details})
                st.session_state.token = result["token"]
                st.session_state.profile = result.get("profile")
                st.session_state.messages = []
                st.rerun()
            except Exception as exc:
                st.error(str(exc))


def load_profile() -> dict:
    if st.session_state.profile is None:
        st.session_state.profile = api("/api/profile", token=st.session_state.token)
        st.session_state.profile = st.session_state.profile.get("profile", {})
    return st.session_state.profile


def save_preferences() -> None:
    try:
        response = api("/api/profile", {
            "diet": DIETS[st.session_state.pref_diet],
            "city": st.session_state.pref_city,
            "allergens": [x.strip().lower() for x in st.session_state.pref_allergens.split(",") if x.strip()],
            "address": st.session_state.pref_address,
            "budget": st.session_state.pref_budget,
            "address_lat": st.session_state.pref_lat or None,
            "address_lng": st.session_state.pref_lng or None,
        }, st.session_state.token)
        st.session_state.profile = response["profile"]
        st.toast("Preferences saved")
    except Exception as exc:
        st.error(str(exc))


def preference_form(profile: dict) -> None:
    diet_label = next((label for label, value in DIETS.items() if value == profile.get("diet")), "Vegetarian")
    with st.form("preferences_form"):
        st.selectbox("Diet", list(DIETS), index=list(DIETS).index(diet_label), key="pref_diet")
        st.selectbox("City", CITY_OPTIONS, index=CITY_OPTIONS.index(profile.get("city", "Bengaluru")) if profile.get("city") in CITY_OPTIONS else 0, key="pref_city")
        st.text_input("Allergens to avoid", value=", ".join(profile.get("allergens", [])), key="pref_allergens")
        st.text_input("Delivery address", value=profile.get("address", ""), key="pref_address")
        st.number_input("Default budget (₹)", min_value=1, max_value=100000, value=int(profile.get("budget", 500)), step=50, key="pref_budget")
        st.caption("Optional map pin for a more precise delivery ETA.")
        st.number_input("Latitude", min_value=-90.0, max_value=90.0, value=float(profile.get("address_lat") or 0), format="%.5f", key="pref_lat")
        st.number_input("Longitude", min_value=-180.0, max_value=180.0, value=float(profile.get("address_lng") or 0), format="%.5f", key="pref_lng")
        st.form_submit_button("Save preferences", type="primary", on_click=save_preferences)


def stream_chat(message: str, trace_box, tool_names: list[str]) -> Iterator[str]:
    request = urllib.request.Request(
        api_base() + "/api/chat/stream",
        data=json.dumps({"message": message}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {st.session_state.token}"},
    )
    try:
        response = urllib.request.urlopen(request, timeout=60)
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read()).get("error", f"Chat returned {exc.code}")
        except Exception:
            detail = f"Chat returned {exc.code}"
        raise RuntimeError(detail) from exc
    with response:
        event, data, trace = None, [], []
        for raw_line in response:
            line = raw_line.decode("utf-8").rstrip("\r\n")
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data.append(line[6:])
            elif not line and event:
                value = json.loads("\n".join(data)) if data else {}
                if event == "tool":
                    trace.append(TOOL_LABELS.get(value.get("name"), value.get("name", "Tool")))
                    tool_names.append(trace[-1])
                    trace_box.markdown(" → ".join(f"`{x}`" for x in trace))
                elif event == "text":
                    yield value.get("text", "")
                elif event == "done":
                    st.session_state.pending_order = value.get("cart")
                    st.session_state.confirmation_id = value.get("confirmation_id")
                event, data = None, []


@st.fragment(run_every="5s")
def latest_order(token: str) -> None:
    try:
        data = api("/api/orders", token=token)
        if not data.get("orders"):
            st.caption("No orders yet.")
            return
        order = data["orders"][0]
        state = api("/api/tools/track_order", {"order_id": order["id"]}, token)
        st.metric("Latest order", state["status"].replace("_", " "), delta=state["order_id"])
    except Exception as exc:
        st.caption(str(exc))


def chat_view() -> None:
    st.title("What sounds good today?")
    st.caption("Genie checks your profile and previews the basket before you place an order.")
    suggestions = st.pills("Try a prompt", ["Something spicy under ₹300", "A light vegetarian lunch", "Your usual"], key="suggestion")
    if suggestions and st.button("Send suggestion", key="send_suggestion"):
        st.session_state.next_prompt = suggestions
        st.rerun()
    for item in st.session_state.messages:
        with st.chat_message(item["role"]):
            st.markdown(item["content"])
            if item.get("tools"):
                with st.expander("Tool trace"):
                    st.write(" → ".join(item["tools"]))
    prompt = st.session_state.pop("next_prompt", None) or st.chat_input("Tell Genie what you’re craving…", submit_mode="disable")
    if prompt:
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            with st.status("Genie is checking your request", type="compact") as status:
                trace_box = st.empty()
                tools: list[str] = []
                try:
                    reply = st.write_stream(stream_chat(prompt, trace_box, tools))
                    status.update(label="Preview ready" if st.session_state.confirmation_id else "Reply ready", state="complete")
                    st.session_state.messages.append({"role": "assistant", "content": reply, "tools": tools})
                except Exception as exc:
                    status.update(label="Could not complete that request", state="error")
                    st.error(str(exc))
    if st.session_state.confirmation_id:
        cart = st.session_state.pending_order or {"items": [], "total": 0}
        with st.container(border=True):
            st.subheader("Review before ordering")
            for item in cart.get("items", []):
                st.write(f"{item['quantity']} × {item['name']} — ₹{item['price'] * item['quantity']:.0f}")
            st.markdown(f"### Total: ₹{cart.get('total', 0):.0f}")
            if st.button("Place order", type="primary"):
                try:
                    result = api("/api/tools/place_order", {"confirmation_id": st.session_state.confirmation_id}, st.session_state.token)
                    st.session_state.confirmation_id = None
                    st.session_state.pending_order = None
                    st.success(f"Order {result['order_id']} placed.")
                    st.session_state.messages.append({"role": "assistant", "content": f"Order {result['order_id']} is placed. I’ll keep you updated."})
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))


def main() -> None:
    init_state()
    if not st.session_state.token:
        login_view()
        return
    try:
        profile = load_profile()
    except Exception as exc:
        st.error(str(exc))
        if st.button("Log out"):
            st.session_state.token = None
            st.rerun()
        return
    with st.sidebar:
        st.markdown("## Twiggy Genie")
        st.caption(f"{profile.get('city', 'City not set')} · {profile.get('diet', 'diet not set')}")
        with st.expander("Preferences", expanded=False):
            preference_form(profile)
        st.divider()
        st.subheader("Your basket")
        try:
            cart = api("/api/tools/view_cart", {}, st.session_state.token)
            if cart["items"]:
                for item in cart["items"]:
                    st.write(f"{item['quantity']} × {item['name']} — ₹{item['price'] * item['quantity']:.0f}")
                st.markdown(f"**Total: ₹{cart['total']:.0f}**")
            else:
                st.caption("Your basket is empty.")
        except Exception as exc:
            st.error(str(exc))
        st.divider()
        st.subheader("Order updates")
        latest_order(st.session_state.token)
        if st.button("Log out", width="stretch"):
            st.session_state.token = None
            st.session_state.profile = None
            st.session_state.messages = []
            st.session_state.confirmation_id = None
            st.rerun()
    chat_view()


if __name__ == "__main__":
    main()
