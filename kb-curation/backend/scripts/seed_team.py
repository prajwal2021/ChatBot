"""Enter the team into Orbit through its API. Usage: seed_team.py <api base> <kb_session cookie>"""
import json, sys, urllib.request
base, tok = sys.argv[1], sys.argv[2]
def call(method, path, body=None):
    r = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                               headers={"Content-Type": "application/json", "Cookie": f"kb_session={tok}"})
    return json.load(urllib.request.urlopen(r))
t = call("GET", "/api/work/team")
ids = {p["name"].split()[0].lower(): p["id"] for p in t["people"]} | {o["name"].split()[0].lower(): o["id"] for o in t["others"]}
ids.setdefault("prajwal", t["me"])
# name, what they do, part in the team, reports to, and also to
TEAM = [("Kasey", "Director", "director", None, None), ("Anna", "Scrum and project manager", "scrum", "kasey", None),
        ("Prajwal", "Developer", "lead", "anna", "kasey"), ("Sim", "Data", "lead", "anna", "kasey"),
        ("Hedi", "GA Dev", "member", "prajwal", None), ("Kaushik", "GA Dev", "member", "prajwal", None),
        ("Racheal", "GA Data", "member", "sim", None), ("Aryan", "GA Data", "member", "sim", None)]
for name, title, role, boss, also in TEAM:
    body = {"title": title, "org_role": role, "manager_id": ids.get(boss) if boss else None, "no_manager": boss is None,
            "also_reports_to": [ids[also]] if also else []}
    k = name.lower()
    if k in ids:
        call("PUT", f"/api/work/team/{ids[k]}", body); print("set  ", name)
    else:
        ids[k] = call("POST", "/api/work/team/people", {**body, "name": name})["id"]; print("added", name)
