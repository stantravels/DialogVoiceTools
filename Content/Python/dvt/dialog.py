"""Dialogs of a mod and their phrases, read from the game-data CFG Zone Kit exports.

DialogChainPrototypes/<file>.cfg : dialog SID, members, start node.
DialogPrototypes/<file>.cfg      : nodes; phrases are nodes with TextToolPhraseSID.
DialogMemberIndex -1 is the player (pc), n >= 0 is DialogMembers[n].
"""
from collections import deque
from pathlib import Path

from . import cfg, paths

PLAYER = "pc"


def list_dialogs(mod, root=None):
    """[{sid, members, start, file}] for every dialog chain in the mod."""
    result = []
    for data_dir in paths.game_data_dirs(mod, root):
        for path in sorted((data_dir / "DialogChainPrototypes").glob("*.cfg")):
            for key, chain in cfg.parse_file(path).items():
                if not isinstance(chain, dict):
                    continue
                members = [m.get("DialogMemberName", "") for m in cfg.items(chain.get("DialogMembers"))]
                result.append({"sid": chain.get("SID", key), "members": members,
                               "start": chain.get("StartingDialogPrototypeSID", ""),
                               "pc_member": chain.get("IsPCDialogMember", "true").lower() == "true",
                               "file": str(path)})
    return result


def find_dialog(mod, dialog_sid, root=None):
    for item in list_dialogs(mod, root):
        if item["sid"].lower() == dialog_sid.lower():
            return item
    raise KeyError("dialog %r not found in mod %r" % (dialog_sid, mod))


def load_nodes(mod, dialog_sid, root=None):
    """{node_sid: node dict} for nodes whose DialogChainPrototypeSID is dialog_sid (CFG order kept)."""
    nodes = {}
    for data_dir in paths.game_data_dirs(mod, root):
        for path in sorted((data_dir / "DialogPrototypes").glob("*.cfg")):
            for key, node in cfg.parse_file(path).items():
                if isinstance(node, dict) and node.get("DialogChainPrototypeSID", "").lower() == dialog_sid.lower():
                    node["_file"] = str(path)
                    nodes[node.get("SID", key)] = node
    return nodes


def next_sids(node):
    out = []
    for option in cfg.items(node.get("NextDialogOptions")):
        if isinstance(option, dict) and option.get("NextDialogSID"):
            out.append(option["NextDialogSID"])
    # condition nodes keep branches in other indexed structs; collect any NextDialogSID below
    stack = [v for k, v in node.items() if isinstance(v, dict) and k != "NextDialogOptions"]
    while stack:
        item = stack.pop()
        for k, v in item.items():
            if k == "NextDialogSID" and isinstance(v, str) and v:
                out.append(v)
            elif isinstance(v, dict):
                stack.append(v)
    return out


def flow_order(nodes, start):
    """Breadth-first order of node SIDs from the start node; unreachable nodes follow in CFG order."""
    order, seen = [], set()
    queue = deque([start] if start in nodes else [])
    while queue:
        sid = queue.popleft()
        if sid in seen or sid not in nodes:
            continue
        seen.add(sid)
        order.append(sid)
        queue.extend(next_sids(nodes[sid]))
    order.extend(sid for sid in nodes if sid not in seen)
    return order


def load_dialog(mod, dialog_sid, root=None):
    """Dialog with its phrases: [{sid, text_sid, speaker, member_index, order}]."""
    info = find_dialog(mod, dialog_sid, root)
    nodes = load_nodes(mod, info["sid"], root)
    order = flow_order(nodes, info["start"])
    phrases = []
    for rank, sid in enumerate(order):
        node = nodes[sid]
        text_sid = node.get("TextToolPhraseSID", "").strip()
        if not text_sid:
            continue
        try:
            index = int(node.get("DialogMemberIndex", "-1"))
        except ValueError:
            index = -1
        speaker = PLAYER if index < 0 else (info["members"][index] if index < len(info["members"]) else "member_%d" % index)
        phrases.append({"sid": sid, "text_sid": text_sid, "speaker": speaker, "member_index": index,
                        "flow_rank": rank})
    info["phrases"] = phrases
    info["node_count"] = len(nodes)
    return info
