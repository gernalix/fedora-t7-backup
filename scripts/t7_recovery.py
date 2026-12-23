"""Offline Fedora inventory and promotion. No mount, backup or service startup."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import tempfile

ENV = {"PATH": "/usr/sbin:/usr/bin", "LC_ALL": "C", "HOME": "/root"}
MANIFEST = Path("var/lib/t7-restic-backup/manifest")
DATABASE = MANIFEST / "databases/fedora-system-monitor.sqlite3"
MONITOR = Path("var/lib/fedora-system-monitor")
ACCOUNT = r"[a-z_][a-z0-9_-]{0,31}"
UNIT = r"[A-Za-z0-9_][A-Za-z0-9_:@.-]*\.(?:service|socket|timer|path|target|mount|automount)"
ARCH = r"(?:x86_64|i686|noarch|aarch64|ppc64le|s390x)"
RPM = re.compile(r"([a-zA-Z0-9][a-zA-Z0-9._+~-]*)-[^-\s]+-[^-\s]+\.(" + ARCH + r")")
FLATPAK = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"


class Stop(Exception):
    """Only fixed diagnostics, never the contents of files or subprocess errors."""


def require(condition, reason):
    if not condition:
        raise Stop(reason)


def command(*args, capture=True):
    return subprocess.run(args, env=ENV, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                          cwd="/", check=True, text=True).stdout


def plain(path, *, directory=False):
    """Resolve no symlinks, including those in ancestors of imported files."""
    require(path.is_absolute() and ".." not in path.parts, "percorso non assoluto o ambiguo")
    for parent in reversed(path.parents):
        require(stat.S_ISDIR(parent.lstat().st_mode), "percorso non sicuro")
    mode = path.lstat().st_mode
    require(stat.S_ISDIR(mode) if directory else stat.S_ISREG(mode), "tipo di file non sicuro")
    return path


def protected_directory(path):
    plain(path, directory=True)
    for p in (path, *path.parents):
        st = p.stat()
        require(st.st_uid == os.geteuid() and not st.st_mode & 0o022,
                "directory o antenato modificabile da altri utenti")


def private(path):
    protected_directory(path)
    require(stat.S_IMODE(path.stat().st_mode) == 0o700, "directory di recupero non privata")


@contextlib.contextmanager
def locked_work(path):
    private(path)
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Stop("altro recupero in corso") from None
        yield
    finally:
        os.close(fd)


def save(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        json.dump(data, stream, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)


def read(path):
    require(plain(path).stat().st_size <= 16 * 1024**2, "inventario troppo grande")
    return path.read_text(encoding="utf-8")


def release(path):
    # Parse two literal values only. os-release and passwd are never sourced.
    fields = dict(re.findall(r'^(ID|VERSION_ID)="?([a-z0-9]+)"?$', read(path), re.M))
    require(fields.get("ID") == "fedora" and fields.get("VERSION_ID", "").isdigit(),
            "versione Fedora non riconosciuta")
    return fields["VERSION_ID"]


def accounts(root):
    result = {}
    for line in read(root / "etc/passwd").splitlines():
        name, _, uid, gid, _, home, _ = line.split(":")
        if home == "/home/" + name and int(uid) >= 1000:
            require(re.fullmatch(ACCOUNT, name) and name not in result, "account ambiguo")
            result[name] = (int(uid), int(gid))
    return result


def database(root):
    path = root / DATABASE
    # The backup contract is a standalone VACUUM INTO copy, never a live WAL.
    if not os.path.lexists(path):
        return None
    plain(path)
    require(not any(os.path.lexists(str(path) + s) for s in ("-wal", "-shm", "-journal")),
            "copia SQLite con file transitori")
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        require(db.execute("PRAGMA integrity_check").fetchmany(2) == [("ok",)]
                and db.execute("PRAGMA foreign_key_check").fetchone() is None
                and db.execute("SELECT type FROM sqlite_master WHERE name='periodic_metrics'").fetchone()
                == ("table",), "database del monitor non valido")
        return db.execute("SELECT count(*) FROM periodic_metrics").fetchone()[0]


def packages(text):
    result = set()
    invalid = 0
    for line in text.splitlines():
        if match := RPM.fullmatch(line.strip()):
            result.add(".".join(match.groups()))
        elif line.strip():
            invalid += 1
    return result, invalid


def flatpaks(text):
    result = set()
    invalid = 0
    for line in text.splitlines():
        # A missing version leaves two tabs. A version can also contain spaces.
        columns = line.split("\t")
        if len(columns) == 5:
            app, branch, arch, _, remote = columns
            if (all(re.fullmatch(FLATPAK, v) for v in (app, branch, remote))
                    and re.fullmatch(ARCH, arch) and app.count(".") >= 2):
                result.add((remote, f"app/{app}/{arch}/{branch}"))
                continue
        invalid += bool(line.strip())
    return sorted(result), invalid


def units(text):
    enabled = set()
    for line in text.splitlines():
        columns = line.split()
        if len(columns) >= 2 and columns[1] == "enabled" and re.fullmatch(UNIT, columns[0]):
            enabled.add(columns[0])
    return sorted(enabled)


def inventory(root):
    manifest = plain(root / MANIFEST, directory=True)
    all_rpm, bad_all = packages(read(manifest / "rpm-all.txt"))
    requested, bad_user = packages(read(manifest / "rpm-userinstalled.txt"))
    require(all_rpm, "inventario RPM assente o illeggibile")
    # Keep kernel, boot components and key packages under the new installer.
    protected = {spec for spec in all_rpm if re.match(
        r"^(?:kernel|grub2|shim|gpg-pubkey|fedora-release|fedora-repos|systemd-boot)(?:[.-]|$)", spec)}
    warnings = {"rpm-all": bad_all, "rpm-userinstalled": bad_user + len(requested - all_rpm)}
    result = {
        "fedora": release(manifest / "os-release.txt"),
        "accounts": accounts(root),
        "rpm_requested": sorted((requested & all_rpm) - protected),
        "rpm_all": sorted(all_rpm - protected),
        "rpm_manual": sorted(protected),
        "systemd": units(read(manifest / "systemd-enabled.txt")),
        "unparsed": warnings,
    }
    for scope in ("system", "user"):
        name = "flatpak-" + scope
        result[name], warnings[name] = flatpaks(read(manifest / (name + ".txt")))
    # Values from files remain in the private work area. Never emit path names.
    result["etc_review"] = sorted(p.name for p in plain(root / "etc", directory=True).iterdir())
    result["var_lib_review"] = sorted(p.name for p in (root / "var/lib").iterdir())
    return result


def review(work):
    state = json.loads(read(work / "snapshot.json"))
    require(state.get("verified") is True and re.fullmatch("[0-9a-f]{64}", state["id"]),
            "manca un ripristino Restic verificato")
    root = plain(work / "files", directory=True)
    plan = inventory(root)
    plan.update(snapshot=state["id"], monitor_rows=database(root))
    save(work / "piano.json", plan)
    print(f"Fedora {plan['fedora']} · home {len(plan['accounts'])} · "
          f"RPM richiesti {len(plan['rpm_requested'])} · Flatpak "
          f"{len(plan['flatpak-system']) + len(plan['flatpak-user'])} · "
          f"unità abilitate {len(plan['systemd'])} · "
          f"righe inventario da rivedere {sum(plan['unparsed'].values())}", flush=True)
    if plan["monitor_rows"] is None:
        print("Monitor · copia SQLite assente, nessuna sostituzione")
    else:
        print(f"Monitor · integrità e chiavi esterne OK · {plan['monitor_rows']} misure")
    return plan


def new_system(root, target, plan):
    old_id = read(root / "etc/machine-id").strip()
    new_id = read(target / "etc/machine-id").strip()
    require(all(re.fullmatch("[0-9a-f]{32}", value) for value in (old_id, new_id))
            and old_id != new_id, "macchina originale o identità della nuova installazione incerta")
    require(release(target / "usr/lib/os-release") == plan["fedora"],
            "versione Fedora diversa dallo snapshot")


def selected(root, target, plan, args):
    """Fixed trees only. No raw /etc, boot, passwd, RPM DB or device rules."""
    trees = {}
    if args.standard or args.home:
        users = accounts(target)
        chosen = list(plan["accounts"]) if args.standard else args.home
        require(chosen, "nessuna home identificata")
        for name in chosen:
            require(name in users and users[name] == plan["accounts"].get(name),
                    "ricreare prima l'account con gli stessi UID e GID")
            rel = Path("home", name)
            st = plain(root / rel, directory=True).stat()
            require((st.st_uid, st.st_gid) == users[name], "proprietario home diverso dall'account")
            trees[rel] = rel
    if args.standard or args.local:
        for folder in ("usr/local", "opt", "srv", "var/www"):
            rel = Path(folder)
            if os.path.lexists(root / rel):
                trees[rel] = rel
    if args.monitor or (args.standard and plan["monitor_rows"] is not None):
        require(plan["monitor_rows"] is not None, "copia del monitor assente")
        trees[MONITOR / "monitor.sqlite3"] = DATABASE
    for name in args.data:
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]+", name)
                and name.lower() not in {"rpm", "dnf", "dnf5", "libdnf5", "flatpak", "systemd",
                                         "selinux", "containers", "t7-restic-backup",
                                         "networkmanager", "fedora-system-monitor"},
                "directory di sistema esclusa dal trasferimento")
        rel = Path("var/lib", name)
        trees[rel] = rel
    for name in args.unit:
        require(re.fullmatch(UNIT, name) and name.endswith((".service", ".socket", ".timer", ".path"))
                and not name.startswith("t7-"), "unità non ammessa")
        rel = Path("etc/systemd/system", name)
        trees[rel] = rel
    require(trees, "scegliere --standard o i singoli componenti")
    return trees


def mountpoints():
    mounts = json.loads(command("findmnt", "--json", "--list", "-o", "TARGET"))
    return {Path(row["target"]) for row in mounts["filesystems"]}


def live_directory(target, parent):
    live_parent = Path("/") / parent.relative_to(target)
    return live_parent.exists() and parent.samefile(live_parent)


def preflight(root, target, trees, mounts):
    fstab = read(target / "etc/fstab").splitlines()
    for rel, source in trees.items():
        dest = target / rel
        directory = source != DATABASE and source.parts[:3] != ("etc", "systemd", "system")
        plain(root / source, directory=directory)
        for part in dest.parents:
            if part == target:
                break
            if part == target / MONITOR and not os.path.lexists(part):
                continue
            st = plain(part, directory=True).stat()
            require(st.st_uid == os.geteuid() and not st.st_mode & 0o022,
                    "directory sul nuovo disco non protetta")
        for line in fstab:
            fields = line.split()
            if len(fields) >= 2 and not fields[0].startswith("#") and fields[1].startswith("/"):
                required = target / fields[1].lstrip("/")
                require(not dest.is_relative_to(required) or required in mounts,
                        "montare prima i filesystem della nuova installazione")
        require(not any(m.is_relative_to(dest) for m in mounts),
                "destinazione con mount diretto o annidato")
        parent = dest.parent if dest.parent.exists() else dest.parent.parent
        require(not live_directory(target, parent), "destinazione sul sistema attivo")
        if os.path.lexists(dest):
            plain(dest, directory=directory)
        if source == DATABASE:
            require(not any(os.path.lexists(str(dest) + suffix)
                            for suffix in ("-wal", "-shm", "-journal")),
                    "database di destinazione con file transitori")


def transfer(source, dest, *, verify=False):
    if not verify and (not source.is_dir() or not command(
            "find", str(source), "-xdev", "!", "-type", "d", "!", "-type", "f",
            "!", "-type", "l", "-printf", "special", "-quit")):
        # On Btrfs, share unchanged extents with staging where possible.
        command("cp", "--archive", "--one-file-system", "--reflink=auto", "--",
                str(source), str(dest), capture=False)
        return True
    args = ["rsync", "-aHAXS", "--one-file-system", "--numeric-ids", "--no-devices", "--no-specials"]
    if verify:
        args += ["--dry-run", "--checksum", "--itemize-changes", "--out-format=%i"]
    suffix = "/" if source.is_dir() else ""
    return not command(*args, "--", str(source) + suffix, str(dest) + suffix)


def promote(source, dest, snap):
    # Stage on the destination filesystem. A failed transfer leaves the old
    # installation untouched. Never merge partial trees into an existing home.
    if not dest.parent.exists():
        dest.parent.mkdir(mode=0o700)
    vault = dest.parent / (".t7-" + snap[:12] + "-" + dest.name)
    old, new = vault / "originale", vault / "nuovo"
    if os.path.lexists(vault):
        plain(vault, directory=True)
        if (not os.path.lexists(new) and dest.exists()
                and transfer(source, dest, verify=True)):
            return "già verificato"
        raise Stop("trasferimento precedente da rivedere, conservata la copia di sicurezza")
    vault.mkdir(mode=0o700)
    transfer(source, new)
    require(transfer(source, new, verify=True), "verifica rsync fallita")
    if os.path.lexists(dest):
        dest.rename(old)
    try:
        new.rename(dest)
    except BaseException:
        if os.path.lexists(old) and not os.path.lexists(dest):
            old.rename(dest)
        raise
    return "verificato"


def offline_target(work, target, mounts):
    protected_directory(target)
    require(target != Path("/") and target in mounts and target.stat().st_dev != Path("/").stat().st_dev
            and not target.is_relative_to(work)
            and (not work.is_relative_to(target) or work.parent == target)
            and not target.is_relative_to("/mnt/T7_BACKUP"),
            "serve il mount separato di una nuova Fedora spenta")


def files(work, plan, args):
    target = plain(args.target, directory=True)
    root = work / "files"
    mounts = mountpoints()
    offline_target(work, target, mounts)
    new_system(root, target, plan)
    trees = selected(root, target, plan, args)
    require(not any(work.is_relative_to(target / rel) or (target / rel).is_relative_to(work)
                    for rel in trees), "sovrapposizione con la copia privata")
    preflight(root, target, trees, mounts)
    report = {str(rel): {"esistente": os.path.lexists(target / rel), "stato": "previsto"} for rel in trees}
    save(work / "trasferimento.json", report)
    print(f"Alberi o file selezionati {len(report)} · già presenti "
          f"{sum(x['esistente'] for x in report.values())}", flush=True)
    if not args.apply:
        print("Anteprima · consultare trasferimento.json prima di --apply")
        return
    # The next boot uses the target's SELinux policy, never the recovery host's.
    relabel = target / ".autorelabel"
    if os.path.lexists(relabel):
        plain(relabel)
    else:
        relabel.touch(exist_ok=False)
    for count, (rel, source) in enumerate(trees.items(), 1):
        report[str(rel)]["stato"] = promote(root / source, target / rel, plan["snapshot"])
        save(work / "trasferimento.json", report)
        print(f"Verificati {count}/{len(report)}", flush=True)


def flatpak_command(scope, user, action, *options):
    argv = ["/usr/bin/flatpak", action, "--" + scope, *options]
    if scope == "user":
        argv = ["runuser", "-u", user, "--", "/usr/bin/env", "-i", "PATH=/usr/bin",
                "LC_ALL=C", "HOME=/home/" + user, "USER=" + user, *argv]
    return command(*argv)


def software_status(plan, all_rpm, user):
    installed = set(command("rpm", "-qa", "--qf", "%{NAME}.%{ARCH}\n").splitlines())
    require(installed, "nessun RPM installato rilevato")
    status = {
        "rpm": sorted(set(plan["rpm_all" if all_rpm else "rpm_requested"]) - installed),
        "rpm_all_missing": sorted(set(plan["rpm_all"]) - installed),
        "unit_review": sorted(set(plan["systemd"]) - set(units(command(
            "systemctl", "list-unit-files", "--state=enabled", "--no-legend", "--no-pager")))),
    }
    for scope in ("system", "user"):
        key = "flatpak-" + scope
        status[key] = []
        if not plan[key]:
            continue
        installed_refs = {s.removeprefix("app/") for s in flatpak_command(
            scope, user, "list", "--app", "--columns=ref").splitlines()}
        remotes = set(flatpak_command(scope, user, "remotes", "--columns=name").splitlines())
        for remote, ref in plan[key]:
            if ref.removeprefix("app/") not in installed_refs:
                status[key].append({"remote": remote, "ref": ref, "configured": remote in remotes})
    return status


def software(work, plan, args):
    target = Path("/")
    new_system(work / "files", target, plan)
    user = None
    if plan["flatpak-user"]:
        # Bind the user inventory to the account that capture_manifest uses.
        producer = read(Path(__file__).with_name("t7-restic-backup"))
        user, = re.findall(r"runuser -u (" + ACCOUNT + r") -- flatpak list --user ", producer)
        require(user in plan["accounts"] and accounts(target).get(user) == plan["accounts"][user],
                "ricreare prima l'account Flatpak con UID e GID corretti")
    status = software_status(plan, args.all_rpm, user)
    save(work / "software.json", status)
    failures = 0
    if args.apply:
        if status["rpm"]:
            try:
                command("dnf5", "--assumeyes", "--setopt=*.gpgcheck=1", "install",
                        "--skip-unavailable", "--no-allow-downgrade", "--", *status["rpm"],
                        capture=False)
            except subprocess.CalledProcessError:
                failures += 1
        for scope in ("system", "user"):
            for app in status["flatpak-" + scope]:
                if app["configured"]:
                    try:
                        flatpak_command(scope, user, "install", "--noninteractive", "--assumeyes",
                                        "--app", app["remote"], app["ref"])
                    except subprocess.CalledProcessError:
                        failures += 1
        status = software_status(plan, args.all_rpm, user)
        status["failed_commands"] = failures
        save(work / "software.json", status)
    pending = sum(len(status[k]) for k in ("rpm", "flatpak-system", "flatpak-user"))
    print(f"Programmi mancanti nel gruppo scelto {pending} · unità da rivedere "
          f"{len(status['unit_review'])} · nessun servizio avviato dal comando di recupero")
    if args.apply:
        require(not (pending or failures or sum(plan["unparsed"].values())),
                "software parziale, consultare software.json e piano.json")
    else:
        print("Anteprima · consultare software.json prima di --apply")
