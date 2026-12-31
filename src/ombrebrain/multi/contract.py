from .db import require

TOOLS = {
    "confirm": ("Confirm a personally verified account invitation in a direct client only.", {"proof": 64}),
    "hold": ("Store one experience in this channel.", {"content": 8192}),
    "read": ("Read one visible memory.", {"id": 32}),
    "breath_search": ("Search this channel.", {"query": 512}),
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
