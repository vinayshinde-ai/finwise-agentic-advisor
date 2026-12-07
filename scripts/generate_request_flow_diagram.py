#!/usr/bin/env python3
"""Generate docs/request_flow.drawio (the request flow diagram).

Export the PNG with the draw.io desktop app:
    python scripts/generate_request_flow_diagram.py
    /Applications/draw.io.app/Contents/MacOS/draw.io -x -f png --scale 1.5 -b 20 \
        -o docs/request_flow.png docs/request_flow.drawio
"""

from pathlib import Path
from xml.sax.saxutils import escape as _escape

OUT = Path(__file__).resolve().parent.parent / "docs" / "request_flow.drawio"

W, H, GAP, X0 = 250, 100, 60, 60
YA, YB = 150, 430
FW, FH = 250, 70
BLUE = ("#E6F2FA", "#147EBA")
PURPLE = ("#F4EEFF", "#8C4FFF")
GREEN = ("#E6F7F4", "#01A88D")
RED = ("#FDECEC", "#D13212")

ROW_A = [
    ("s1", "Sign in", "Browser authenticates with Cognito (SRP); UI keeps the access token", BLUE),
    ("s2", "Send message", "POST + Bearer token and session id header; reply read as SSE", BLUE),
    ("s3", "Authorize", "AgentCore JWT authorizer checks signature and client_id; session bound to its user", PURPLE),
    ("s4", "Identify user", "User id = username in the validated token (forwarded Authorization header)", PURPLE),
    ("s5", "Sanitize input", "Injection patterns, 4,000-char cap, before any model call", PURPLE),
    ("s6", "Load memory", "AgentCore Memory: long-term facts + last 5 session turns (blocked turns skipped)", PURPLE),
]
# (id, title, body, colour, column) - row B runs right to left
ROW_B = [
    ("s7", "Build agent", "Fresh per-request agent; session turns become its history", PURPLE, 6),
    ("s8", "Call model", "Nova Pro (temp 0.0) via Converse stream with Bedrock Guardrails (crypto blocked)", GREEN, 5),
    ("s9", "Route to tools", "Budget agent · Financial Analysis agent (Yahoo Finance) · Knowledge Base tool", GREEN, 4),
    ("s10", "Retrieve (RAG)", "Bedrock KB: HYBRID · 5 results · threshold 0.4 · Titan V2 + OpenSearch Serverless · cited passages", GREEN, 3),
    ("s11", "Stream answer", "Tokens to browser as SSE; thinking tags filtered", PURPLE, 2),
    ("s12", "Save memory", "Store the exchange under user + session (blocked answers not stored)", PURPLE, 1),
]
# (id, column, row y, text, source step)
FAILURES = [
    ("f3", 3, YA + H + 55, "HTTP 4xx; the container is never invoked", "s3"),
    ("f5", 5, YA + H + 55, "Returns an error message and stops", "s5"),
    ("f7", 6, YB + H + 55, "Memory timeout or error: continue without memory", "s7"),
    ("f8", 5, YB + H + 55, "Guardrail: one generic blocked message, not saved to memory", "s8"),
    ("f10", 3, YB + H + 55, "No passage over threshold: no-source message. Retrieve error: unavailable message. Hybrid rejected: retry SEMANTIC", "s10"),
]


def esc(text: str) -> str:
    return _escape(text, {'"': "&quot;"})


def col_x(col: int) -> int:
    return X0 + (col - 1) * (W + GAP)


def main() -> None:
    cells = []
    edge_ids = iter(range(1, 1000))

    def box(cid, x, y, w, h, title, body, colours, num=None, dashed=False):
        heading = f"<b>{num}  {title}</b>" if num else f"<b>{title}</b>"
        value = esc(heading + "<br/><span style='font-size:10px'>" + body + "</span>")
        style = (
            f"rounded=1;whiteSpace=wrap;html=1;fillColor={colours[0]};strokeColor={colours[1]};"
            "strokeWidth=2;fontSize=12;fontColor=#232F3E;spacing=6;" + ("dashed=1;" if dashed else "")
        )
        cells.append(
            f'<mxCell id="{cid}" value="{value}" style="{style}" vertex="1" parent="1">'
            f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>'
        )

    def edge(src, dst, colour="#545B64", dashed=False):
        style = (
            f"edgeStyle=orthogonalEdgeStyle;rounded=1;html=1;endArrow=block;endFill=1;strokeColor={colour};"
            "strokeWidth=2;" + ("dashed=1;" if dashed else "")
        )
        cells.append(
            f'<mxCell id="e{next(edge_ids)}" value="" style="{style}" edge="1" parent="1" source="{src}" target="{dst}">'
            '<mxGeometry relative="1" as="geometry"/></mxCell>'
        )

    title = esc(
        '<b>FinWise — Request Flow</b><br/><span style="font-size:13px">One chat message, browser to streamed '
        "answer · Amazon Bedrock AgentCore · us-east-1</span>"
    )
    cells.append(
        f'<mxCell id="t1" value="{title}" style="text;html=1;align=left;verticalAlign=top;whiteSpace=wrap;'
        'fontSize=24;fontColor=#232F3E;" vertex="1" parent="1"><mxGeometry x="60" y="20" width="1400" height="70" as="geometry"/></mxCell>'
    )
    for i, (cid, title_, body, colours) in enumerate(ROW_A, 1):
        box(cid, col_x(i), YA, W, H, title_, body, colours, num=i)
    for i, (cid, title_, body, colours, col) in enumerate(ROW_B, 7):
        box(cid, col_x(col), YB, W, H, title_, body, colours, num=i)
    steps = [s[0] for s in ROW_A] + [s[0] for s in ROW_B]
    for src, dst in zip(steps, steps[1:]):
        edge(src, dst)
    for cid, col, y, text, src in FAILURES:
        box(cid, col_x(col), y, FW, FH, "If it fails", text, RED, dashed=True)
        edge(src, cid, colour=RED[1], dashed=True)

    legend = esc(
        "<b>Legend</b><br/>Blue: client and identity · Purple: AgentCore Runtime logic (runs in a private subnet "
        "in us-east-1a; egress via NAT) · Green: Bedrock models and retrieval · Red dashed: failure behavior"
    )
    cells.append(
        f'<mxCell id="lg" value="{legend}" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#FFFFFF;strokeColor=#879196;'
        f'fontSize=11;fontColor=#232F3E;align=left;spacing=8;" vertex="1" parent="1">'
        f'<mxGeometry x="60" y="{YB + H + 55 + FH + 40}" width="1800" height="60" as="geometry"/></mxCell>'
    )
    xml = (
        '<mxfile host="app.diagrams.net"><diagram id="flow" name="FinWise Request Flow"><mxGraphModel dx="1800" '
        'dy="1100" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" '
        'pageScale="1" pageWidth="1960" pageHeight="900" math="0" shadow="0"><root><mxCell id="0"/>'
        '<mxCell id="1" parent="0"/>' + "".join(cells) + "</root></mxGraphModel></diagram></mxfile>"
    )
    OUT.write_text(xml)
    print("Wrote", OUT)


if __name__ == "__main__":
    main()
