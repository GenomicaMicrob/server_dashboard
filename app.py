"""Dashboard de recursos y gestión de usuarios para un servidor Ubuntu.

Variables de entorno:
  DASH_USER / DASH_PASS   credenciales de acceso (obligatorias)
  DASH_HOST / DASH_PORT   por defecto 127.0.0.1:8080
Para gestionar usuarios debe ejecutarse como root (useradd, usermod, ...).
"""
import datetime
import glob
import hashlib
import grp
import json
import logging
import os
import pwd
import re
import secrets
import sqlite3
import stat
import smtplib
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from email.message import EmailMessage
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
VERSION = "1.0.0"
STATIC = Path(__file__).parent / "static"
USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")

DATA_MOUNT = "/"  # punto de montaje de los datos de usuarios (se fija al arrancar)


@asynccontextmanager
async def lifespan(_app):
    global DATA_MOUNT
    DATA_MOUNT = quota_mount()
    threading.Thread(target=sampler, daemon=True).start()  # muestreo del historial
    yield


app = FastAPI(title="Server Dashboard", version=VERSION, docs_url=None, redoc_url=None, lifespan=lifespan)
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
    """Uso del montaje de datos (DASH_USERS_ROOT), que es el que se llena; no solo el de /."""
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
        "version": VERSION,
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


PW_DEFAULTS = {"minlen": 8, "dcredit": 0, "ucredit": 0, "lcredit": 0, "ocredit": 0,
               "minclass": 0, "maxrepeat": 0, "usercheck": 1, "gecoscheck": 0, "enforce_for_root": 0}


def get_policy():
    """Política de contraseñas del servidor (libpwquality): pwquality.conf y las opciones de pam_pwquality."""
    rules, src = dict(PW_DEFAULTS), []

    def apply(k, v):
        if k in rules:
            try:
                rules[k] = int(v)
            except ValueError:
                pass
    for f in ["/etc/security/pwquality.conf", *sorted(glob.glob("/etc/security/pwquality.conf.d/*.conf"))]:
        try:
            for line in open(f):
                line = line.split("#", 1)[0].strip()
                if "=" in line:
                    k, v = line.split("=", 1)
                    apply(k.strip(), v.strip())
            src.append(f)
        except OSError:
            pass
    try:  # las opciones en la línea de PAM tienen prioridad sobre el archivo .conf
        for line in open("/etc/pam.d/common-password"):
            if line.lstrip().startswith("#") or "pam_pwquality.so" not in line:
                continue
            for tok in line.split():
                if tok == "enforce_for_root":
                    rules["enforce_for_root"] = 1
                elif tok == "reject_username":
                    rules["usercheck"] = 1
                elif "=" in tok:
                    k, v = tok.split("=", 1)
                    apply(k, v)
            src.append("/etc/pam.d/common-password")
    except OSError:
        pass
    return {"rules": rules, "sources": src}


@app.get("/api/password-policy", dependencies=[Depends(auth)])
def password_policy():
    return get_policy()


def policy_issues(pw: str, user: str, R: dict, words=()) -> list:
    """Misma comprobación que el panel en el navegador (sin diccionario ni difok)."""
    out = []
    n = lambda rx: len(re.findall(rx, pw))
    if len(pw) < R["minlen"]:
        out.append(f"mínimo {R['minlen']} caracteres")
    for label, credit, k in (("dígitos", R["dcredit"], n(r"\d")), ("mayúsculas", R["ucredit"], n(r"[A-Z]")),
                             ("minúsculas", R["lcredit"], n(r"[a-z]")), ("símbolos", R["ocredit"], n(r"[^A-Za-z0-9]"))):
        if credit < 0 and k < -credit:
            out.append(f"al menos {-credit} {label}")
    classes = sum(1 for rx in (r"\d", r"[A-Z]", r"[a-z]", r"[^A-Za-z0-9]") if re.search(rx, pw))
    if R["minclass"] > 0 and classes < R["minclass"]:
        out.append(f"al menos {R['minclass']} tipos de caracteres")
    if R["maxrepeat"] > 0 and re.search(r"(.)\1{%d,}" % R["maxrepeat"], pw):
        out.append(f"más de {R['maxrepeat']} caracteres iguales seguidos")
    if R["usercheck"] and len(user) >= 3 and user.lower() in pw.lower():
        out.append("contiene el nombre de usuario")
    if R["gecoscheck"] and any(w in pw.lower() for w in words):
        out.append("contiene palabras de sus datos personales")
    return out


def shadow_entry(name: str):
    try:
        for line in open("/etc/shadow"):
            f = line.rstrip("\n").split(":")
            if f and f[0] == name and len(f) > 2:
                return f
    except OSError:
        pass
    return None


def record_password(name: str, pw: str):
    """Tras fijar una contraseña desde el panel, guarda si cumplía la política y la huella de su hash."""
    f = shadow_entry(name)
    if not f:
        return
    try:
        words = [w for w in re.split(r"[^a-z0-9áéíóúñü]+", pwd.getpwnam(name).pw_gecos.split(",")[0].lower()) if len(w) > 3]
    except KeyError:
        words = []
    why = policy_issues(pw, name, get_policy()["rules"], words)
    with _db_lock:
        _db.execute("INSERT OR REPLACE INTO pwaudit VALUES (?,?,?,?,?)",
                    (name, hashlib.sha256(f[1].encode()).hexdigest(), 0 if why else 1, int(time.time()), "; ".join(why)))
        _db.commit()


def pw_status(name: str, ch: dict) -> dict:
    """ok (verde) / bad (rojo) / none (sin contraseña) / unknown. El panel no ve contraseñas, solo el hash."""
    f = shadow_entry(name)
    if not f:
        return {"state": "unknown", "reasons": ["No se pudo leer /etc/shadow"]}
    h = f[1]
    if h == "":
        return {"state": "bad", "reasons": ["Sin contraseña: cualquiera puede entrar"]}
    core = h.lstrip("!")
    if core in ("", "*"):
        return {"state": "none", "reasons": ["Sin contraseña (acceso solo por clave SSH)"]}
    reasons = []
    algo = {"$y$": "yescrypt", "$6$": "SHA-512", "$5$": "SHA-256", "$2": "bcrypt", "$1$": "MD5", "$7$": "scrypt"}
    name_algo = next((v for k, v in algo.items() if core.startswith(k)), "DES")
    if name_algo in ("MD5", "DES"):
        reasons.append(f"Hash débil ({name_algo}); cambia la contraseña para regenerarlo")
    try:
        age = int(time.time() // 86400) - int(f[2])
        mx = int(ch.get("Maximum number of days between password change", "99999"))
        if 0 < mx < 99999 and age > mx:
            reasons.append(f"Caducada: cambiada hace {age} días (máximo {mx})")
    except ValueError:
        age = None
    with _db_lock:
        row = _db.execute("SELECT h, ok, at, why FROM pwaudit WHERE user=?", (name,)).fetchone()
    verified = None
    if row and row[0] == hashlib.sha256(h.encode()).hexdigest():
        verified = row[2]
        if not row[1]:
            reasons.append("Incumplía la política al establecerla desde el panel: " + (row[3] or ""))
    state = "bad" if reasons else ("ok" if row and row[0] == hashlib.sha256(h.encode()).hexdigest() else "unknown")
    if state == "unknown":
        reasons.append("Cambiada fuera del panel: no se puede comprobar su fortaleza (el panel no ve la contraseña). Cámbiala desde aquí para verificarla.")
    elif state == "ok":
        reasons.append("Cumplía la política del servidor al establecerla desde el panel.")
    return {"state": state, "reasons": reasons, "algo": name_algo, "age_days": age, "verified_at": verified}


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


def last_logins() -> dict:
    """uid -> (timestamp, host/tty) leyendo /var/log/lastlog (registros de 292 B: int32 tiempo, 32 B línea, 256 B host)."""
    out, rec = {}, 292
    try:
        with open("/var/log/lastlog", "rb") as f:
            for p in pwd.getpwall():
                if not 1000 <= p.pw_uid < 65534:
                    continue
                f.seek(p.pw_uid * rec)
                b = f.read(rec)
                if len(b) < rec:
                    continue
                t = struct.unpack("<i", b[:4])[0]
                if t > 0:
                    host = b[36:].split(b"\0", 1)[0].decode(errors="replace") or b[4:36].split(b"\0", 1)[0].decode(errors="replace")
                    out[p.pw_uid] = (t, host)
    except OSError:
        pass
    return out


def proc_counts() -> dict:
    c = {}
    for p in psutil.process_iter(["username"]):
        u = p.info["username"]
        if u:
            c[u] = c.get(u, 0) + 1
    return c


@app.get("/api/users", dependencies=[Depends(auth)])
def list_users():
    sudo, online, ll, pc, emails = sudoers(), logged_in(), last_logins(), proc_counts(), get_emails()
    return [
        {"name": p.pw_name, "uid": p.pw_uid, "home": p.pw_dir, "shell": p.pw_shell,
         "sudo": p.pw_name in sudo, "locked": locked(p.pw_name), "online": p.pw_name in online,
         "fullname": gecos_fields(p.pw_gecos)["fullname"], "email": emails.get(p.pw_name, ""),
         "last_login": ll.get(p.pw_uid, (None, ""))[0], "last_host": ll.get(p.pw_uid, (None, ""))[1],
         "procs": pc.get(p.pw_name, 0)}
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
        record_password(u.name, u.password)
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
    record_password(name, body.password)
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


class ShellReq(BaseModel):
    shell: str


def allowed_shells() -> set:
    """Shells válidas: las de /etc/shells más las de cuenta sin acceso."""
    s = {"/usr/sbin/nologin", "/bin/false"}
    try:
        s |= {l.strip() for l in open("/etc/shells") if l.startswith("/")}
    except OSError:
        pass
    return s


@app.post("/api/users/{name}/shell", dependencies=[Depends(auth)])
def set_shell(name: str, body: ShellReq):
    human_user(name)
    if body.shell not in allowed_shells():
        raise HTTPException(400, "Shell no permitida")
    run(["usermod", "-s", body.shell, name])
    return {"ok": True}


GECOS_KEYS = ("fullname", "room", "work_phone", "home_phone", "other")


def gecos_fields(g: str) -> dict:
    p = (g.split(",", 4) + [""] * 5)[:5]
    return dict(zip(GECOS_KEYS, p))


def expire_iso(v):
    """'Jan 05, 2027' (chage en inglés) -> '2027-01-05'; None si no caduca."""
    if not v or v == "never":
        return None
    try:
        return datetime.datetime.strptime(v, "%b %d, %Y").date().isoformat()
    except ValueError:
        return None


class Expire(BaseModel):
    date: str | None = None


@app.post("/api/users/{name}/expire", dependencies=[Depends(auth)])
def set_expire(name: str, body: Expire):
    human_user(name)
    if locked(name):
        raise HTTPException(409, "La cuenta está bloqueada; desbloquéala antes de cambiar su fecha de expiración")
    if body.date:
        try:
            arg = datetime.date.fromisoformat(body.date).isoformat()
        except ValueError:
            raise HTTPException(400, "Fecha no válida")
    else:
        arg = "-1"  # nunca caduca
    run(["chage", "-E", arg, name])
    return {"ok": True}


@app.get("/api/users/{name}/info", dependencies=[Depends(auth)])
def user_info(name: str):
    pw = human_user(name)
    env = {**os.environ, "LC_ALL": "C"}  # chage en inglés para leer las claves
    out = subprocess.run(["chage", "-l", name], capture_output=True, text=True, env=env).stdout
    ch = {}
    for line in out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            ch[k.strip()] = v.strip()
    created = None
    try:  # fecha de creación del home (birth time); en sistemas sin soporte devuelve 0
        b = subprocess.run(["stat", "-c", "%W", pw.pw_dir], capture_output=True, text=True).stdout.strip()
        if b.isdigit() and int(b) > 0:
            created = int(b)
    except OSError:
        pass
    try:
        primary = grp.getgrgid(pw.pw_gid).gr_name
    except KeyError:
        primary = str(pw.pw_gid)
    return {**gecos_fields(pw.pw_gecos), "email": get_emails().get(name, ""), "mail_configured": mail_configured(), "pw": pw_status(name, ch), "gid": pw.pw_gid,
            "primary_group": primary, "created": created,
            "password_last_change": ch.get("Last password change"),
            "password_expires": ch.get("Password expires"),
            "account_expires": ch.get("Account expires"),
            "account_expires_iso": expire_iso(ch.get("Account expires"))}


class Gecos(BaseModel):
    fullname: str = ""
    room: str = ""
    work_phone: str = ""
    home_phone: str = ""
    other: str = ""


@app.post("/api/users/{name}/gecos", dependencies=[Depends(auth)])
def set_gecos(name: str, body: Gecos):
    human_user(name)
    vals = [getattr(body, k).strip() for k in GECOS_KEYS]
    for i, v in enumerate(vals):
        if len(v) > 128 or any(c in v for c in ":\n\r\0") or (i < 4 and "," in v):
            raise HTTPException(400, "Datos no válidos (sin dos puntos ni saltos de línea; comas solo en «Otros»; máx. 128)")
    run(["usermod", "-c", ",".join(vals).rstrip(","), name])
    return {"ok": True}


class EmailReq(BaseModel):
    email: str = ""


@app.post("/api/users/{name}/email", dependencies=[Depends(auth)])
def set_email(name: str, body: EmailReq):
    human_user(name)
    e = body.email.strip()
    if e and (len(e) > 254 or not EMAIL_RE.match(e)):
        raise HTTPException(400, "Correo no válido")
    with _db_lock:
        if e:
            _db.execute("INSERT OR REPLACE INTO emails VALUES (?, ?)", (name, e))
        else:
            _db.execute("DELETE FROM emails WHERE user = ?", (name,))
        _db.commit()
    return {"ok": True}


@app.post("/api/users/{name}/email/test", dependencies=[Depends(auth)])
def test_email(name: str):
    human_user(name)
    to = get_emails().get(name)
    if not to:
        raise HTTPException(409, "El usuario no tiene correo guardado")
    host = os.uname().nodename
    send_mail(to, f"Prueba desde {host}", f"Hola {name},\n\nEste es un correo de prueba enviado desde el panel del servidor {host}.\n")
    return {"ok": True, "to": to}


@app.post("/api/users/{name}/sudo/{state}", dependencies=[Depends(auth)])
def sudo_toggle(name: str, state: str):
    if state not in ("on", "off"):
        raise HTTPException(400, "Estado inválido")
    human_user(name)
    run(["usermod", "-aG", "sudo", name] if state == "on" else ["gpasswd", "-d", name, "sudo"])
    return {"ok": True}


@app.delete("/api/users/{name}", dependencies=[Depends(auth)])
def delete_user(name: str, remove_home: bool = False):
    pw = human_user(name)
    if name in logged_in():
        raise HTTPException(409, "El usuario tiene una sesión activa; bloquéalo primero")
    home = os.path.normpath(pw.pw_dir)
    r = subprocess.run(["userdel"] + (["-r"] if remove_home else []) + [name], capture_output=True, text=True)
    gone = not pwd_has(name)
    if not gone:
        raise HTTPException(400, (r.stderr or r.stdout).strip() or "No se pudo eliminar al usuario")
    removed, note = None, (r.stderr or "").strip()
    if remove_home:
        # userdel -r se salta el home si no es del usuario, está en otro montaje, etc.: lo borramos nosotros si es seguro
        if os.path.lexists(home):
            parent = os.path.dirname(home)
            ok_place = (parent == USERS_ROOT or parent == "/home") and home not in (USERS_ROOT, "/home") \
                and not os.path.islink(home) and not os.path.ismount(home) and os.path.realpath(parent) == parent
            if ok_place:
                subprocess.run(["rm", "-rf", "--one-file-system", "--", home], capture_output=True)
            else:
                note = f"No se borró {home}: ruta fuera de {USERS_ROOT} y /home"
        removed = not os.path.lexists(home)
        if not removed and not note:
            note = f"No se pudo borrar {home}"
    with _db_lock:
        _db.execute("DELETE FROM emails WHERE user = ?", (name,))
        _db.execute("DELETE FROM pwaudit WHERE user = ?", (name,))
        _db.commit()
    log.info("user.delete name=%s remove_home=%s removed=%s", name, remove_home, removed)
    return {"ok": True, "home": home, "home_removed": removed, "note": note}


def pwd_has(name: str) -> bool:
    try:
        pwd.getpwnam(name)
        return True
    except KeyError:
        return False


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

# ---------- correo de los usuarios (guardado en el SQLite del panel, no en /etc/passwd) ----------
_db.execute("CREATE TABLE IF NOT EXISTS emails (user TEXT PRIMARY KEY, email TEXT)")
_db.execute("CREATE TABLE IF NOT EXISTS pwaudit (user TEXT PRIMARY KEY, h TEXT, ok INTEGER, at INTEGER, why TEXT)")
_db.commit()
EMAIL_RE = re.compile(r"^[^@\s:,;<>\"']+@[^@\s:,;<>\"']+\.[^@\s:,;<>\"']+$")
SMTP_HOST = os.environ.get("DASH_SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("DASH_SMTP_PORT", "587"))
SMTP_USER = os.environ.get("DASH_SMTP_USER", "")
SMTP_PASS = os.environ.get("DASH_SMTP_PASS", "")
SMTP_FROM = os.environ.get("DASH_SMTP_FROM", "") or SMTP_USER
SMTP_SECURITY = os.environ.get("DASH_SMTP_SECURITY", "starttls").lower()  # starttls | ssl | none


def get_emails() -> dict:
    with _db_lock:
        return dict(_db.execute("SELECT user, email FROM emails").fetchall())


def mail_configured() -> bool:
    return bool(SMTP_HOST and SMTP_FROM)


def send_mail(to: str, subject: str, body: str):
    if not mail_configured():
        raise HTTPException(409, "SMTP sin configurar (DASH_SMTP_HOST y DASH_SMTP_FROM en /etc/server-dashboard.env)")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = SMTP_FROM, to, subject
    msg.set_content(body)
    try:
        cls = smtplib.SMTP_SSL if SMTP_SECURITY == "ssl" else smtplib.SMTP
        with cls(SMTP_HOST, SMTP_PORT, timeout=15) as c:
            if SMTP_SECURITY == "starttls":
                c.starttls()
            if SMTP_USER:
                c.login(SMTP_USER, SMTP_PASS)
            c.send_message(msg)
    except (smtplib.SMTPException, OSError) as ex:
        raise HTTPException(502, f"No se pudo enviar: {ex}")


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
