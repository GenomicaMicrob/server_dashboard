"""Dashboard de recursos y gestión de usuarios para un servidor Ubuntu.

Variables de entorno:
  DASH_USER / DASH_PASS   credenciales de acceso (obligatorias)
  DASH_HOST / DASH_PORT   por defecto 127.0.0.1:8080
Para gestionar usuarios debe ejecutarse como root (useradd, usermod, ...).
"""
import grp
import json
import logging
import os
import pwd
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List

import psutil
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel

DASH_USER = os.environ.get("DASH_USER", "")
DASH_PASS = os.environ.get("DASH_PASS", "")
STATIC = Path(__file__).parent / "static"
USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")

DATA_MOUNT = "/"  # punto de montaje de los datos de usuarios (se fija al arrancar)


@asynccontextmanager
async def lifespan(_app):
    global DATA_MOUNT
    DATA_MOUNT = quota_mount()
    threading.Thread(target=sampler, daemon=True).start()  # muestreo del historial
    yield


app = FastAPI(title="Server Dashboard", docs_url=None, redoc_url=None, lifespan=lifespan)
security = HTTPBasic()
CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def auth(request: Request, creds: HTTPBasicCredentials = Depends(security)):
    ok = secrets.compare_digest(creds.username.encode(), DASH_USER.encode()) & \
         secrets.compare_digest(creds.password.encode(), DASH_PASS.encode())
    if not (DASH_USER and DASH_PASS and ok):
        raise HTTPException(401, "Credenciales inválidas", {"WWW-Authenticate": "Basic"})
    # Basic auth se reenvía solo entre sitios: exigir cabecera propia en escrituras (anti-CSRF)
    if request.method != "GET":
        if request.headers.get("x-requested-with") != "dashboard":
            raise HTTPException(403, "Falta cabecera X-Requested-With")
        # registro de auditoría de todas las acciones que modifican el sistema (sin contraseñas)
        log.warning("%s %s por %s", request.method, request.url.path, creds.username)


# ---------- recursos ----------
_last_net = {"t": time.time(), "io": psutil.net_io_counters()}


def data_usage():
    """Uso del montaje de datos (/raid1), que es el que se llena; no solo el de /."""
    try:
        u = psutil.disk_usage(DATA_MOUNT)
    except OSError:
        return None
    return {"mount": DATA_MOUNT, "total": u.total, "used": u.used, "free": u.free, "percent": u.percent}


def _sysinfo():
    os_name = "Linux"
    try:
        for l in open("/etc/os-release"):
            if l.startswith("PRETTY_NAME="):
                os_name = l.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    cpu = ""
    try:
        for l in open("/proc/cpuinfo"):
            if l.startswith("model name"):
                cpu = " ".join(l.split(":", 1)[1].split())
                break
    except OSError:
        pass
    return {"os": os_name, "kernel": os.uname().release, "cpu": cpu,
            "threads": psutil.cpu_count(logical=True), "ram": psutil.virtual_memory().total}


SYSINFO = _sysinfo()


@app.get("/api/stats", dependencies=[Depends(auth)])
def stats(all_procs: bool = False):
    now, io = time.time(), psutil.net_io_counters()
    dt = max(now - _last_net["t"], 1e-6)
    rx = (io.bytes_recv - _last_net["io"].bytes_recv) / dt
    tx = (io.bytes_sent - _last_net["io"].bytes_sent) / dt
    _last_net.update(t=now, io=io)

    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    disks = []
    for p in psutil.disk_partitions(all=False):
        if p.fstype in ("squashfs", "tmpfs", "overlay") or p.mountpoint.startswith("/snap"):
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except OSError:
            continue
        disks.append({"mount": p.mountpoint, "total": u.total, "used": u.used, "percent": u.percent})

    procs = []
    for p in psutil.process_iter(["pid", "name", "username", "uids", "cpu_percent", "memory_percent"]):
        i = p.info
        u = i.pop("uids", None)
        if all_procs or (u is not None and 1000 <= u.real < 65534):  # solo usuarios creados, sin root ni del sistema
            procs.append(i)
    top = sorted(procs, key=lambda x: (x["cpu_percent"] or 0), reverse=True)[:8]

    temps = []
    try:
        for name, entries in psutil.sensors_temperatures().items():
            temps += [{"label": f"{name} {e.label}".strip(), "current": e.current} for e in entries[:2]]
    except (AttributeError, OSError):
        pass

    return {
        "cpu": psutil.cpu_percent(),
        "cores": psutil.cpu_percent(percpu=True),
        "load": os.getloadavg(),
        "mem": {"total": vm.total, "used": vm.total - vm.available, "percent": vm.percent},
        "swap": {"total": sw.total, "used": sw.used, "percent": sw.percent},
        "disks": disks,
        "net": {"rx": rx, "tx": tx},
        "uptime": int(now - psutil.boot_time()),
        "top": top,
        "temps": temps[:4],
        "hostname": os.uname().nodename,
        "sys": SYSINFO,
        "data": data_usage(),
    }


# ---------- usuarios ----------
def run(cmd, stdin=None):
    r = subprocess.run(cmd, input=stdin, capture_output=True, text=True)
    if r.returncode != 0:
        raise HTTPException(400, (r.stderr or r.stdout).strip() or "Error al ejecutar comando")
    return r.stdout


def check_name(name: str):
    if not USERNAME_RE.match(name):
        raise HTTPException(400, "Nombre inválido (minúsculas, dígitos, _ y -; máx. 32)")


def check_password(pw: str):
    if len(pw) < 8:
        raise HTTPException(400, "La contraseña debe tener al menos 8 caracteres")
    # chpasswd lee una línea "usuario:contraseña": un salto de línea permitiría cambiar otra cuenta (p. ej. root)
    if CTRL_RE.search(pw):
        raise HTTPException(400, "La contraseña no puede contener saltos de línea ni caracteres de control")


def human_user(name: str):
    """Solo usuarios 'normales' (uid >= 1000) y nunca root."""
    try:
        pw = pwd.getpwnam(name)
    except KeyError:
        raise HTTPException(404, "Usuario no existe")
    if pw.pw_uid < 1000 or pw.pw_uid == 65534:
        raise HTTPException(403, "No se permite modificar usuarios del sistema")
    return pw


def sudoers():
    try:
        return set(grp.getgrnam("sudo").gr_mem)
    except KeyError:
        return set()


def locked(name: str) -> bool:
    out = subprocess.run(["passwd", "-S", name], capture_output=True, text=True).stdout.split()
    return len(out) > 1 and out[1] == "L"


def logged_in():
    return {u.name for u in psutil.users()}


def kill_sessions(name: str):
    """Cierra las sesiones interactivas (shells y SSH): procesos con terminal.
    Los programas que ya corrían en segundo plano (nohup, etc.) no se tocan."""
    for p in psutil.process_iter(["username"]):
        try:
            if p.info["username"] == name and p.terminal():
                p.kill()
        except (psutil.Error, OSError):
            pass


@app.get("/api/users", dependencies=[Depends(auth)])
def list_users():
    sudo, online = sudoers(), logged_in()
    return [
        {"name": p.pw_name, "uid": p.pw_uid, "home": p.pw_dir, "shell": p.pw_shell,
         "sudo": p.pw_name in sudo, "locked": locked(p.pw_name), "online": p.pw_name in online}
        for p in pwd.getpwall() if 1000 <= p.pw_uid < 65534
    ]


class NewUser(BaseModel):
    name: str
    password: str
    sudo: bool = False


@app.post("/api/users", dependencies=[Depends(auth)])
def create_user(u: NewUser):
    check_name(u.name)
    check_password(u.password)
    cmd = ["useradd", "-m", "-s", "/bin/bash"]
    if os.path.isdir(USERS_ROOT):  # el home va donde mide la pestaña Espacio
        cmd += ["-b", USERS_ROOT]
    run(cmd + [u.name])
    try:
        run(["chpasswd"], f"{u.name}:{u.password}\n")
        if u.sudo:
            run(["usermod", "-aG", "sudo", u.name])
        if quota_enabled(quota_mount()):  # cuota por defecto para usuarios nuevos
            set_quota(u.name, QUOTA_SOFT_GB, QUOTA_HARD_GB)
    except HTTPException:  # no dejar un usuario a medias, sin contraseña
        subprocess.run(["userdel", "-r", u.name], capture_output=True)
        raise
    return {"ok": True}


class Password(BaseModel):
    password: str


@app.post("/api/users/{name}/password", dependencies=[Depends(auth)])
def set_password(name: str, body: Password):
    human_user(name)
    check_password(body.password)
    run(["chpasswd"], f"{name}:{body.password}\n")
    return {"ok": True}


@app.post("/api/users/{name}/lock", dependencies=[Depends(auth)])
def lock(name: str):
    human_user(name)
    run(["usermod", "-L", "-e", "1", name])  # -e 1: caducada, también bloquea claves SSH
    kill_sessions(name)
    return {"ok": True}


@app.post("/api/users/{name}/unlock", dependencies=[Depends(auth)])
def unlock(name: str):
    human_user(name)
    run(["usermod", "-U", "-e", "", name])
    return {"ok": True}


@app.post("/api/users/{name}/sudo/{state}", dependencies=[Depends(auth)])
def sudo_toggle(name: str, state: str):
    if state not in ("on", "off"):
        raise HTTPException(400, "Estado inválido")
    human_user(name)
    run(["usermod", "-aG", "sudo", name] if state == "on" else ["gpasswd", "-d", name, "sudo"])
    return {"ok": True}


@app.delete("/api/users/{name}", dependencies=[Depends(auth)])
def delete_user(name: str, remove_home: bool = False):
    human_user(name)
    if name in logged_in():
        raise HTTPException(409, "El usuario tiene una sesión activa; bloquéalo primero")
    run(["userdel"] + (["-r"] if remove_home else []) + [name])
    return {"ok": True}


# ---------- grupos ----------
EXTRA_GROUPS = {"sudo", "docker"}


def group_ok(name: str):
    try:
        g = grp.getgrnam(name)
    except KeyError:
        raise HTTPException(404, "Grupo no existe")
    if not (1000 <= g.gr_gid < 65534 or name in EXTRA_GROUPS):
        raise HTTPException(403, "No se permite modificar grupos del sistema")
    return g


def primary_members(gid: int):
    return [p.pw_name for p in pwd.getpwall() if p.pw_gid == gid]


@app.get("/api/groups", dependencies=[Depends(auth)])
def list_groups():
    out = []
    for g in grp.getgrall():
        if 1000 <= g.gr_gid < 65534 or g.gr_name in EXTRA_GROUPS:
            prim = primary_members(g.gr_gid)
            out.append({"name": g.gr_name, "gid": g.gr_gid, "primary": prim,
                        "members": sorted(set(g.gr_mem) | set(prim)),
                        "system": g.gr_name in EXTRA_GROUPS})
    return out


class NewGroup(BaseModel):
    name: str


@app.post("/api/groups", dependencies=[Depends(auth)])
def create_group(g: NewGroup):
    check_name(g.name)
    run(["groupadd", g.name])
    return {"ok": True}


@app.delete("/api/groups/{name}", dependencies=[Depends(auth)])
def delete_group(name: str):
    g = group_ok(name)
    if name in EXTRA_GROUPS or primary_members(g.gr_gid):
        raise HTTPException(409, "No se puede eliminar este grupo")
    run(["groupdel", name])
    return {"ok": True}


@app.post("/api/groups/{name}/members/{user}", dependencies=[Depends(auth)])
def group_add(name: str, user: str):
    group_ok(name)
    human_user(user)
    run(["gpasswd", "-a", user, name])
    return {"ok": True}


@app.delete("/api/groups/{name}/members/{user}", dependencies=[Depends(auth)])
def group_remove(name: str, user: str):
    g = group_ok(name)
    human_user(user)
    if user in primary_members(g.gr_gid):
        raise HTTPException(400, "Es el grupo primario del usuario")
    run(["gpasswd", "-d", user, name])
    return {"ok": True}


# ---------- claves SSH ----------
# Se ejecuta como el propio usuario (runuser) para que un symlink en su home no pueda engañar a root.
KEYS_SCRIPT = r'''
import base64, hashlib, json, os, pwd, sys
req = json.load(sys.stdin)
d = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, ".ssh")
f = os.path.join(d, "authorized_keys")
TYPES = {"ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384",
         "ecdsa-sha2-nistp521", "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com"}
def fp(b):
    return "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(b, validate=True)).digest()).decode().rstrip("=")
def parse(line):
    p = line.split(None, 2)
    if len(p) >= 2 and p[0] in TYPES:
        try:
            return {"type": p[0], "fp": fp(p[1]), "comment": p[2] if len(p) > 2 else ""}
        except Exception:
            pass
    return None
try:
    with os.fdopen(os.open(f, os.O_RDONLY | os.O_NOFOLLOW)) as h:
        lines = h.read().splitlines()
except FileNotFoundError:
    lines = []
op = req["op"]
if op == "add":
    k = req["key"].strip()
    new = None if ("\n" in k or "\r" in k) else parse(k)
    if new is None:
        sys.exit("Clave pública inválida (formato: tipo base64 comentario)")
    if any((parse(l) or {}).get("fp") == new["fp"] for l in lines):
        sys.exit("La clave ya existe")
    lines.append(k)
elif op == "del":
    kept = [l for l in lines if (parse(l) or {}).get("fp") != req["fp"]]
    if len(kept) == len(lines):
        sys.exit("Clave no encontrada")
    lines = kept
if op in ("add", "del"):
    os.makedirs(d, mode=0o700, exist_ok=True)
    tmp = f + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w") as h:
        h.write("\n".join(lines) + ("\n" if lines else ""))
    os.replace(tmp, f)
print(json.dumps([x for x in map(parse, lines) if x]))
'''


def keys_op(name: str, **req):
    human_user(name)
    r = subprocess.run(["runuser", "-u", name, "--", sys.executable, "-I", "-c", KEYS_SCRIPT],
                       input=json.dumps(req), capture_output=True, text=True)
    if r.returncode:
        err = r.stderr.strip().splitlines()
        raise HTTPException(400, err[-1] if err else "Error al gestionar claves")
    return json.loads(r.stdout)


class Key(BaseModel):
    key: str


@app.get("/api/users/{name}/keys", dependencies=[Depends(auth)])
def keys_list(name: str):
    return keys_op(name, op="list")


@app.post("/api/users/{name}/keys", dependencies=[Depends(auth)])
def keys_add(name: str, k: Key):
    if len(k.key) > 8192:
        raise HTTPException(400, "Clave demasiado larga")
    return keys_op(name, op="add", key=k.key)


@app.delete("/api/users/{name}/keys", dependencies=[Depends(auth)])
def keys_del(name: str, fp: str):
    return keys_op(name, op="del", fp=fp)


# ---------- historial ----------
DB_PATH = os.environ.get("DASH_DB", str(Path(__file__).parent / "history.db"))
SAMPLE_EVERY, KEEP_DAYS = 10, 7
RANGES = {"1h": 3600, "6h": 21600, "24h": 86400, "7d": 604800}
_db = sqlite3.connect(DB_PATH, check_same_thread=False)
_db.execute("CREATE TABLE IF NOT EXISTS samples "
            "(ts INTEGER PRIMARY KEY, cpu REAL, mem REAL, rx REAL, tx REAL, disk REAL, raid REAL)")
if "raid" not in {r[1] for r in _db.execute("PRAGMA table_info(samples)")}:  # migración de BD antiguas
    _db.execute("ALTER TABLE samples ADD COLUMN raid REAL")
_db.commit()
_db_lock = threading.Lock()


def cpu_times():
    t = psutil.cpu_times()
    total = sum(t) - getattr(t, "guest", 0) - getattr(t, "guest_nice", 0)
    return total, t.idle + getattr(t, "iowait", 0)


def sampler():
    # CPU propio por deltas de cpu_times: psutil.cpu_percent() comparte estado y falsearía /api/stats
    prev_io, prev_t, (prev_tot, prev_idle), n = psutil.net_io_counters(), time.time(), cpu_times(), 0
    while True:
        time.sleep(SAMPLE_EVERY)
        try:  # un fallo puntual (disco lleno, BD bloqueada) no debe parar el historial para siempre
            io, now, (tot, idle) = psutil.net_io_counters(), time.time(), cpu_times()
            dt = max(now - prev_t, 1e-6)
            cpu = 100 * (1 - (idle - prev_idle) / max(tot - prev_tot, 1e-6))
            row = (int(now), cpu, psutil.virtual_memory().percent,
                   (io.bytes_recv - prev_io.bytes_recv) / dt, (io.bytes_sent - prev_io.bytes_sent) / dt,
                   psutil.disk_usage("/").percent, psutil.disk_usage(DATA_MOUNT).percent)
            prev_io, prev_t, prev_tot, prev_idle = io, now, tot, idle
            with _db_lock:
                _db.execute("INSERT OR REPLACE INTO samples (ts,cpu,mem,rx,tx,disk,raid) VALUES (?,?,?,?,?,?,?)", row)
                n += 1
                if n % 360 == 0:
                    _db.execute("DELETE FROM samples WHERE ts < ?", (int(now) - KEEP_DAYS * 86400,))
                _db.commit()
        except Exception:
            log.exception("Muestreo del historial fallido; se reintentará en el siguiente ciclo")
            try:
                with _db_lock:
                    _db.rollback()
            except Exception:
                pass


@app.get("/api/history", dependencies=[Depends(auth)])
def history(range: str = "1h"):
    secs = RANGES.get(range)
    if not secs:
        raise HTTPException(400, "Rango inválido")
    bucket = max(SAMPLE_EVERY, secs // 300)
    with _db_lock:
        rows = _db.execute(
            "SELECT ts/?*?, avg(cpu), avg(mem), avg(rx), avg(tx), avg(disk), avg(raid) FROM samples "
            "WHERE ts >= ? GROUP BY 1 ORDER BY 1", (bucket, bucket, int(time.time()) - secs)).fetchall()
    return [dict(zip(("t", "cpu", "mem", "rx", "tx", "disk", "raid"), r)) for r in rows]


# ---------- discos y RAID ----------
def lsblk():
    cols = "NAME,TYPE,SIZE,FSTYPE,MODEL,ROTA,TRAN"
    for mp in ("MOUNTPOINTS", "MOUNTPOINT"):  # lsblk antiguo solo conoce MOUNTPOINT
        r = subprocess.run(["lsblk", "-J", "-b", "-o", f"{cols},{mp}"], capture_output=True, text=True)
        if r.returncode == 0:
            return json.loads(r.stdout)["blockdevices"]
    raise HTTPException(500, "lsblk falló: " + r.stderr.strip())


def disk_node(n, fs):
    mps = [m for m in (n.get("mountpoints") or [n.get("mountpoint")]) if m]
    mounts = []
    for m in mps:
        if m == "[SWAP]":
            continue
        try:
            u = psutil.disk_usage(m)
        except OSError:
            continue
        mounts.append({"path": m, "total": u.total, "used": u.used, "free": u.free, "percent": u.percent})
    if mounts and n["name"] not in fs:  # un md aparece bajo cada miembro: contarlo una vez
        fs[n["name"]] = mounts[0]
    return {"name": n["name"], "type": n["type"], "size": int(n["size"] or 0), "fstype": n.get("fstype"),
            "swap": "[SWAP]" in mps, "mounts": mounts,
            "children": [disk_node(c, fs) for c in n.get("children", [])]}


def raids():
    try:
        txt = open("/proc/mdstat").read()
    except OSError:
        return []
    out, cur = [], None
    for line in txt.splitlines():
        m = re.match(r"^(md\w+)\s*:\s*(\S+)\s+(.*)$", line)
        if m:
            rest = m.group(3)
            lvl = re.search(r"\b(raid\d+|linear)\b", rest)
            members = [{"name": a, "failed": b == "F", "spare": b == "S"}
                       for a, b in re.findall(r"(\w+)\[\d+\](?:\((\w)\))?", rest)]
            cur = {"name": m.group(1), "state": m.group(2), "level": lvl.group(1) if lvl else None,
                   "members": members, "status": "", "progress": None, "action": None,
                   "degraded": any(x["failed"] for x in members) or m.group(2) == "inactive"}
            out.append(cur)
        elif cur:
            s = re.search(r"\[(\d+)/(\d+)\]\s+\[([U_]+)\]", line)
            if s:
                cur["status"] = s.group(3)
                cur["degraded"] = cur["degraded"] or "_" in s.group(3)
            p = re.search(r"(resync|recovery|reshape|check)\s*=\s*([\d.]+)%", line)
            if p:
                cur["action"], cur["progress"] = p.group(1), float(p.group(2))
    return out


@app.get("/api/disks", dependencies=[Depends(auth)])
def disks():
    fs, out = {}, []
    for d in lsblk():
        if d["type"] != "disk":
            continue
        node = disk_node(d, fs)
        node.update(model=(d.get("model") or "").strip(), tran=d.get("tran"),
                    ssd=str(d.get("rota")).lower() in ("0", "false"))
        out.append(node)
    total = sum(m["total"] for m in fs.values())
    used = sum(m["used"] for m in fs.values())
    return {"disks": out, "raids": raids(), "totals": {"total": total, "used": used, "free": total - used}}


# ---------- homes de usuarios ----------
USERS_ROOT = os.path.normpath(os.environ.get("DASH_USERS_ROOT", "/raid1/users"))
_db.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)")
_row = _db.execute("SELECT v FROM kv WHERE k='homes'").fetchone()
homes = json.loads(_row[0]) if _row else {"state": "idle"}
_homes_lock = threading.Lock()
log = logging.getLogger("uvicorn.error")


def uid_info(uid):
    try:
        p = pwd.getpwuid(uid)
        return p.pw_name, p.pw_dir
    except KeyError:
        return f"uid {uid}", None


def du_total(path: str) -> int:
    # prioridad de I/O baja: no estorbar a los usuarios mientras se mide
    r = subprocess.run(["nice", "-n", "10", "ionice", "-c", "2", "-n", "7", "du", "-sx", "-B1", "--", path],
                       capture_output=True, timeout=3600)
    if not r.stdout:
        raise OSError(r.stderr.decode(errors="replace").strip() or "du falló")
    return int(r.stdout.split(b"\t")[0])


def save_homes():
    with _db_lock:
        _db.execute("INSERT OR REPLACE INTO kv VALUES ('homes', ?)", (json.dumps(homes),))
        _db.commit()


def measure(u):
    try:
        u["size"], u["error"] = du_total(u["path"]), None
    except (OSError, subprocess.TimeoutExpired) as ex:
        u["size"], u["error"] = None, str(ex) or "tiempo agotado"


def do_homes():
    try:
        dirs = sorted((e for e in os.scandir(USERS_ROOT) if e.is_dir(follow_symlinks=False)), key=lambda e: e.name)
        users = [{"name": e.name, "path": e.path, "owner": uid_info(e.stat(follow_symlinks=False).st_uid)[0],
                  "size": None, "error": None} for e in dirs]
        homes.update(total=len(users), done=0, users=users)

        def one(u):
            measure(u)
            with _homes_lock:
                homes["done"] += 1

        with ThreadPoolExecutor(3) as ex:
            list(ex.map(one, users))
        users.sort(key=lambda u: -(u["size"] or 0))
        homes.update(state="done", finished=time.time())
        save_homes()
    except Exception as ex:  # cualquier fallo debe dejar el estado en 'error', nunca en 'running' para siempre
        log.exception("Medición de homes fallida")
        homes.update(state="error", error=str(ex) or type(ex).__name__)


@app.get("/api/homes", dependencies=[Depends(auth)])
def homes_status():
    fs = None
    try:
        u = psutil.disk_usage(USERS_ROOT)
        fs = {"total": u.total, "used": u.used, "free": u.free, "percent": u.percent}
    except OSError:
        pass
    return {**homes, "root": USERS_ROOT, "fs": fs}


@app.post("/api/homes/refresh", dependencies=[Depends(auth)])
def homes_refresh():
    with _homes_lock:
        if homes.get("state") == "running":
            raise HTTPException(409, "Ya se está midiendo")
        homes.clear()
        homes.update(state="running", started=time.time(), total=0, done=0, users=[])
    threading.Thread(target=do_homes, daemon=True).start()
    return {"ok": True}


@app.post("/api/homes/{name}/refresh", dependencies=[Depends(auth)])
def home_refresh(name: str):
    u = next((x for x in homes.get("users", []) if x["name"] == name), None)
    if not u:
        raise HTTPException(404, "Home no encontrado")
    measure(u)
    if homes.get("state") != "running":
        homes["users"].sort(key=lambda x: -(x["size"] or 0))
        save_homes()
    return {"ok": True}


# ---------- cuotas de disco (requiere usrquota en el montaje de USERS_ROOT) ----------
GIB = 1024 ** 3
QUOTA_SOFT_GB = float(os.environ.get("DASH_QUOTA_SOFT_GB", "15"))  # límite blando por defecto (GiB)
QUOTA_HARD_GB = float(os.environ.get("DASH_QUOTA_HARD_GB", "20"))  # límite duro por defecto (GiB)
# línea de repquota: nombre o uid, flags (-- / +- ...), usado, blando, duro (en KiB)
QUOTA_LINE = re.compile(r"^(\S+)\s+[-+]{2}\s+(\d+)\s+(\d+)\s+(\d+)")


def quota_mount() -> str:
    """Punto de montaje que contiene USERS_ROOT: ahí se aplican las cuotas."""
    best = "/"
    for p in psutil.disk_partitions(all=True):
        mp = p.mountpoint
        if (USERS_ROOT == mp or USERS_ROOT.startswith(mp.rstrip("/") + "/")) and len(mp) > len(best):
            best = mp
    return best


def quota_cmd(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        raise HTTPException(500, "Falta el paquete 'quota' (sudo apt install quota)")


def quota_enabled(m: str) -> bool:
    try:
        out = quota_cmd(["quotaon", "-pu", m]).stdout
    except HTTPException:
        return False
    return any(l.startswith("user quota") and l.rstrip().endswith("is on") for l in out.splitlines())


def require_quota(m: str):
    if not quota_enabled(m):
        raise HTTPException(409, f"Las cuotas no están activas en {m} (ver INSTALL.md, Cuotas de disco)")


def quota_report():
    m = quota_mount()
    on, users = quota_enabled(m), {}
    if on:
        for line in quota_cmd(["repquota", "-u", "-n", m]).stdout.splitlines():
            x = QUOTA_LINE.match(line)
            if not x:
                continue
            name = x.group(1)
            if name.isdigit():  # repquota -n muestra uids; los pasamos a nombres
                try:
                    name = pwd.getpwuid(int(name)).pw_name
                except KeyError:
                    continue
            users[name] = {"used": int(x.group(2)) * 1024, "soft": int(x.group(3)) * 1024,
                           "hard": int(x.group(4)) * 1024}
    return {"enabled": on, "mount": m, "soft_gb": QUOTA_SOFT_GB, "hard_gb": QUOTA_HARD_GB, "users": users}


def set_quota(name: str, soft_gb: float, hard_gb: float):
    kb = lambda gb: round(gb * GIB / 1024)  # setquota trabaja en KiB; inodos sin límite (0 0)
    r = quota_cmd(["setquota", "-u", name, str(kb(soft_gb)), str(kb(hard_gb)), "0", "0", quota_mount()])
    if r.returncode:
        raise HTTPException(400, (r.stderr or r.stdout).strip() or "setquota falló")


class QuotaReq(BaseModel):
    soft_gb: float
    hard_gb: float


@app.get("/api/quotas", dependencies=[Depends(auth)])
def quotas():
    return quota_report()


@app.post("/api/users/{name}/quota", dependencies=[Depends(auth)])
def user_quota(name: str, q: QuotaReq):
    human_user(name)
    if not (0 < q.soft_gb <= q.hard_gb):
        raise HTTPException(400, "El límite blando debe ser mayor que 0 y no superar al duro")
    require_quota(quota_mount())
    set_quota(name, q.soft_gb, q.hard_gb)
    return {"ok": True}


@app.post("/api/quotas/default", dependencies=[Depends(auth)])
def quotas_default():
    require_quota(quota_mount())
    names = [p.pw_name for p in pwd.getpwall() if 1000 <= p.pw_uid < 65534]
    for n in names:
        set_quota(n, QUOTA_SOFT_GB, QUOTA_HARD_GB)
    return {"ok": True, "count": len(names)}


# ---------- explorador y borrado ----------
PROTECTED_PREFIXES = ("/bin", "/boot", "/dev", "/etc", "/lib", "/lib32", "/lib64", "/libx32", "/proc",
                      "/root", "/run", "/sbin", "/sys", "/usr", "/snap", "/var/lib", str(Path(__file__).parent.resolve()))


def safe_path(p: str) -> str:
    if not isinstance(p, str) or not p.startswith("/") or "\0" in p:
        raise HTTPException(400, "Ruta inválida")
    n = os.path.normpath(p)
    if n.startswith("//"):
        n = n[1:]
    parent = os.path.dirname(n)
    if n != "/" and os.path.realpath(parent) != parent:
        raise HTTPException(400, "La ruta contiene enlaces simbólicos")
    return n


def protected_reason(p: str, mounts: set, homes: set):
    if p == "/" or p in mounts:
        return "es un punto de montaje"
    if p == "/home" or p == USERS_ROOT or os.path.dirname(p) == USERS_ROOT or p in homes:
        return "es el home de un usuario (elimina al usuario desde la pestaña Usuarios)"
    if any(p == x or p.startswith(x + "/") for x in PROTECTED_PREFIXES):
        return "es una ruta del sistema protegida"
    if any(m.startswith(p + "/") for m in mounts):
        return "contiene un punto de montaje"
    # carpetas que contienen algo protegido (p. ej. /var con /var/lib, /opt con el panel, /raid1 con los homes)
    if any(x.startswith(p + "/") for x in (*PROTECTED_PREFIXES, USERS_ROOT, *homes)):
        return "contiene una ruta protegida"
    return None


def mount_set():
    return {x.mountpoint for x in psutil.disk_partitions(all=True)}


def home_set():
    return {x.pw_dir for x in pwd.getpwall() if x.pw_uid >= 1000 or x.pw_uid == 0}


def du_sizes(p: str, depth: bool):
    # prioridad de I/O baja, igual que en los homes: no estorbar a los usuarios
    cmd = ["nice", "-n", "10", "ionice", "-c", "2", "-n", "7", "du", "-0", "-x", "-B1"] + \
          (["-a", "--max-depth=1"] if depth else ["-s"]) + ["--", p]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=180)
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "Carpeta demasiado grande para medirla a tiempo; entra en una subcarpeta")
    sizes = {}
    for rec in r.stdout.split(b"\0"):
        if b"\t" in rec:
            s, path = rec.split(b"\t", 1)
            sizes[path] = int(s)
    return sizes


@app.get("/api/fs/list", dependencies=[Depends(auth)])
def fs_list(path: str):
    p = safe_path(path)
    try:
        if not stat.S_ISDIR(os.lstat(p).st_mode):
            raise HTTPException(400, "No es un directorio")
        names = list(os.scandir(p))
    except OSError as e:
        raise HTTPException(400, e.strerror or "No se puede leer")
    sizes = du_sizes(p, True)
    mounts, homes = mount_set(), home_set()
    entries, skipped = [], 0
    for e in names:
        try:
            e.path.encode()
            s = e.stat(follow_symlinks=False)
        except (UnicodeEncodeError, OSError):
            skipped += 1
            continue
        kind = "dir" if stat.S_ISDIR(s.st_mode) else "link" if stat.S_ISLNK(s.st_mode) else \
               "file" if stat.S_ISREG(s.st_mode) else "other"
        entries.append({"name": e.name, "path": e.path, "kind": kind,
                        "size": sizes.get(os.fsencode(e.path), s.st_blocks * 512),
                        "owner": uid_info(s.st_uid)[0], "mtime": int(s.st_mtime),
                        "mount": e.path in mounts, "why": protected_reason(e.path, mounts, homes)})
    entries.sort(key=lambda x: -x["size"])
    return {"path": p, "parent": None if p == "/" else (os.path.dirname(p) or "/"),
            "total": sizes.get(os.fsencode(p), sum(x["size"] for x in entries)),
            "entries": entries[:500], "more": max(len(entries) - 500, 0), "skipped": skipped}


def rm_tree(dirfd: int, dev: int):
    """Borra el contenido de dirfd sin seguir enlaces ni cruzar montajes (todo relativo a descriptores)."""
    for e in list(os.scandir(dirfd)):
        if e.is_dir(follow_symlinks=False):
            sub = os.open(e.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dirfd)
            try:
                if os.fstat(sub).st_dev != dev:
                    raise OSError(f"{e.name} es otro sistema de archivos")
                rm_tree(sub, dev)
            finally:
                os.close(sub)
            os.rmdir(e.name, dir_fd=dirfd)
        else:
            os.unlink(e.name, dir_fd=dirfd)


def delete_path(p: str) -> int:
    parts = [c for c in p.split("/") if c]
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for c in parts[:-1]:  # recorrer sin seguir enlaces: nadie puede desviar el borrado a otra ruta
            nfd = os.open(c, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
        name = parts[-1]
        s = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if stat.S_ISDIR(s.st_mode):
            freed = du_sizes(p, False).get(os.fsencode(p), 0)
            sub = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            try:
                rm_tree(sub, s.st_dev)
            finally:
                os.close(sub)
            os.rmdir(name, dir_fd=fd)
        else:
            freed = s.st_blocks * 512 if s.st_nlink == 1 else 0
            os.unlink(name, dir_fd=fd)
        return freed
    finally:
        os.close(fd)


class DelReq(BaseModel):
    paths: List[str]


@app.post("/api/fs/delete", dependencies=[Depends(auth)])
def fs_delete(req: DelReq):
    if not req.paths or len(req.paths) > 200:
        raise HTTPException(400, "Entre 1 y 200 rutas")
    mounts, homes, results = mount_set(), home_set(), []
    for raw in req.paths:
        try:
            p = safe_path(raw)
            why = protected_reason(p, mounts, homes)
            if why:
                raise HTTPException(403, "No permitido: " + why)
            freed = delete_path(p)
            log.warning("fs.delete %s liberado=%d", p, freed)
            results.append({"path": raw, "ok": True, "freed": freed})
        except HTTPException as e:
            results.append({"path": raw, "ok": False, "error": e.detail})
        except (OSError, RecursionError) as e:
            results.append({"path": raw, "ok": False, "error": getattr(e, "strerror", None) or str(e)})
    return {"results": results, "freed": sum(r.get("freed", 0) for r in results)}


@app.get("/", dependencies=[Depends(auth)])
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


if __name__ == "__main__":
    if not (DASH_USER and DASH_PASS):
        raise SystemExit("Define DASH_USER y DASH_PASS")
    if os.geteuid() != 0:
        print("AVISO: sin root la gestión de usuarios fallará.")
    psutil.cpu_percent()
    uvicorn.run(app, host=os.environ.get("DASH_HOST", "127.0.0.1"),
                port=int(os.environ.get("DASH_PORT", "8080")))
