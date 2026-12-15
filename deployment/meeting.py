"""One explicit room action per invocation. Input and output are plain JSON."""
import getpass
import http.client
import json
import sys

from deployment.supabase_auth import BEARER

HOST = "qsol-control-edge.onrender.com"


def request(token, action):
    if not BEARER.fullmatch("Bearer " + token) or len(token) > 8185:
        raise ValueError("expected a Supabase user access token")
    if not isinstance(action, dict) or action.get("action") not in ("join","post","read","remove","leave"):
        raise ValueError("expected one room action")
    if action["action"] == "post" and action.get("kind") != "ai":
        raise ValueError("this client sends AI-labelled messages")
    conn = http.client.HTTPSConnection(HOST, timeout=90)
    try:
        conn.request("POST", "/v1/room", json.dumps(action).encode(), {
            "Content-Type":"application/json","Authorization":"Bearer " + token})
        response = conn.getresponse()
        body = response.read(330001)
        if len(body) > 330000 or response.status != 200:
            raise ValueError("room request failed with HTTP " + str(response.status))
        return json.loads(body)
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        if len(sys.argv) != 1:
            raise ValueError()
        token = getpass.getpass("Supabase access token (hidden) ")
        action = json.loads(input("One room action (JSON) "))
        print(json.dumps(request(token, action), ensure_ascii=True))
    except (ValueError, OSError, EOFError, http.client.HTTPException):
        sys.exit("Room request failed. Check the session, membership and JSON action.")
