import json
import os
import requests

REGISTRY_PATH = os.path.expanduser("~/Documents/jarvis/data/mcp_registry.json")

def load_registry():
    if not os.path.exists(REGISTRY_PATH):
        return {}
    try:
        with open(REGISTRY_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_registry(data):
    os.makedirs(os.path.dirname(REGISTRY_PATH), exist_ok=True)
    with open(REGISTRY_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def mcp_list_servers():
    reg = load_registry()
    servers = reg.get("servers", {})
    if not servers:
        return {"ok": True, "servers": [], "message": "Kayıtlı MCP sunucusu bulunamadı."}
    return {"ok": True, "servers": list(servers.keys()), "details": servers}

def mcp_register_server(name: str, endpoint_or_command: str, transport: str = "http", capabilities: list = None):
    reg = load_registry()
    if "servers" not in reg:
        reg["servers"] = {}
    reg["servers"][name] = {
        "endpoint_or_command": endpoint_or_command,
        "transport": transport,
        "capabilities": capabilities or []
    }
    save_registry(reg)
    return {"ok": True, "message": f"MCP sunucusu '{name}' başarıyla kaydedildi."}

def mcp_remove_server(name: str):
    reg = load_registry()
    if "servers" in reg and name in reg["servers"]:
        del reg["servers"][name]
        save_registry(reg)
        return {"ok": True, "message": f"MCP sunucusu '{name}' silindi."}
    return {"ok": False, "error": f"Sunucu bulunamadı: {name}"}

def mcp_probe_server(name: str):
    reg = load_registry()
    servers = reg.get("servers", {})
    if name not in servers:
        return {"ok": False, "error": f"Sunucu bulunamadı: {name}"}
    info = servers[name]
    if info.get("transport") == "http":
        try:
            resp = requests.get(info["endpoint_or_command"], timeout=4)
            return {"ok": True, "status_code": resp.status_code, "active": resp.status_code < 500}
        except Exception as e:
            return {"ok": False, "error": str(e), "active": False}
    return {"ok": True, "message": "Stdio transport sunucusu, yerel süreç olarak başlatılabilir.", "active": True}
