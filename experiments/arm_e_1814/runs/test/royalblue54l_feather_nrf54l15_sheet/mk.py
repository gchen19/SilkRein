import json, sys
s = json.load(open('orig.spec.json'))
d = json.load(open(sys.argv[1]))
roles = d.get("_roles", {}); mir = d.get("_mirror", {})
for p in s["parts"]:
    if p["ref"] in mir: p["mirror"] = mir[p["ref"]]
    if p["ref"] in roles: p["role"] = roles[p["ref"]]
s["draw"] = d["draw"]
json.dump(s, open('royalblue54l_feather_nrf54l15_sheet.spec.json', 'w'), indent=1)
