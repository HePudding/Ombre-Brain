from .db import require

TOOLS = {
    "set_name": ("Persist an explicit nickname: here or shared (direct only).", {"scope": 8, "value": 80}),
    "clear_name": ("Withdraw your nickname for here or shared.", {"scope": 8}),
    "name": ("Resolve your own nickname, optionally overriding for this turn.", {"current": -80}),
    "agent_preference": ("Read the agent’s published preference.", {}),
    "associate": ("Link two visible events, first must be yours.", {"id": 32, "other": 32}),
    "related": ("Recall linked experiences.", {"id": 32}),
    "archive": ("Hide your event from recall.", {"id": 32}),
    "archived": ("List your archived experiences.", {}),
    "correct": ("Replace your text, preserving attribution.", {"id": 32, "content": 8192}),
    "forget": ("Purge your event and index entries from live storage.", {"id": 32}),
    "breath": ("Resurface recent experiences and commitments.", {}),
    "today": ("Review today in UTC.", {}),
    "feel": ("Recall explicit feelings only.", {}),
    "promises": ("Review commitments.", {}),
    "relationships": ("Review relationships and subjects.", {}),
    "export": ("Export up to 20 visible events. Pass the last id to continue.", {"before": -32}),
    "confirm": ("Confirm a personally verified account invitation in a direct client only.", {"proof": 64}),
    "hold": ("Store one experience in this channel.", {"content": 8192, "kind": -16, "subject": -32, "feeling": -256}),
    "read": ("Read one visible memory.", {"id": 32}),
    "breath_search": ("Search this channel.", {"query": 512, "mode": -8}),
}


def describe():
    return [
        {
            "name": name,
            "description": desc,
            "inputSchema": {
                "type": "object",
                "required": [k for k, n in fields.items() if n > 0],
                "additionalProperties": False,
                "properties": {k: {"type": "string", "minLength": 1, "maxLength": abs(n)} for k, n in fields.items()},
            },
        }
        for name, (desc, fields) in TOOLS.items()
    ]


def validate(name, args):
    require(name in TOOLS and isinstance(args, dict))
    fields = TOOLS[name][1]
    require(args.keys() <= fields.keys())
    for k, n in fields.items():
        if n < 0 and k not in args:
            continue
        v = args.get(k)
        require(isinstance(v, str) and v.strip() and len(v) <= abs(n) and "\x00" not in v)
