"""Turns a scan into recommendations: catalogue rules plus a few heuristics. No Qt here."""

from __future__ import annotations

import glob
import os
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from windiskcleaner import actions, games, offline, system, winapp2
from windiskcleaner.rules import OFFLINE_RULES, RULES, Action, Rule, Safety, question, recycle_bin
from windiskcleaner.scanner import FileInfo, ScanResult, key, scan, under
from windiskcleaner.strings import fmt_date, fmt_size, pick

DAY = 86400
OLD_DAYS = 730
IDLE_PROJECT_DAYS = 180
IDLE_PROJECT_MIN = 50 << 20
ARCHIVE_MIN = 100 << 20
ORPHAN_MIN = 500 << 20
WHOLE_MIN = 50 << 20  # for the rules that ask about whole folders, one by one
COPIES_MIN = 1 << 30  # less is not worth reading the files whole to compare them

# Folder names that a build tool can recreate from the project's own files.
# Rebuildable folder -> files that must sit next to it for it to be a project's build output
# (glob patterns). () = the name alone is proof. Generic names like "build" or "bin" need a
# marker: without one they may be the user's own folders.
_JS = ("package.json",)
_PY = ("pyproject.toml", "setup.py", "setup.cfg", "requirements*.txt", "Pipfile", "uv.lock")
_GRADLE = ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")
_DOTNET = ("*.csproj", "*.fsproj", "*.vbproj", "*.sln")
MARKERS: dict[str, tuple[str, ...]] = {
    "node_modules": (), ".next": _JS, ".nuxt": _JS, ".svelte-kit": _JS, ".turbo": _JS,
    ".angular": ("angular.json",), ".parcel-cache": (), "dist": _JS + _PY,
    ".venv": (), "venv": _PY, ".tox": ("tox.ini",) + _PY, ".nox": ("noxfile.py",),
    ".pytest_cache": (), ".mypy_cache": (), ".ruff_cache": (), "__pycache__": (),
    "target": ("Cargo.toml", "pom.xml"),
    "build": _GRADLE + _JS + _PY + ("CMakeLists.txt", "pubspec.yaml", "meson.build"),
    ".gradle": _GRADLE, ".dart_tool": ("pubspec.yaml",), ".cxx": _GRADLE,
    "bin": _DOTNET, "obj": _DOTNET,
}
# ponytail: the scanner stops looking for names inside a matched folder, so a project kept
# inside a plain folder called "build" or "bin" (no marker) is not seen. Rare; pass the
# markers to the scanner if it shows up.
REGENERABLE = tuple(MARKERS)

VIDEO = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".wav"}
PACKED = {".zip", ".rar", ".7z"}
INSTALLER = {".exe", ".msi", ".iso"}
# A virtual machine is a folder of files that only work together. The big ones, then what else
# a folder holding just one machine may contain (VMware, VirtualBox).
DISK_IMAGE = {".vmdk", ".vdi", ".vhd", ".vhdx", ".ova"}
_VM_BIG = DISK_IMAGE | {".vmem", ".vmss", ".vmsn", ".sav"}
_VM_SETUP = (".vmx", ".vbox")
_VM_SMALL = {*_VM_SETUP, ".vmxf", ".vmsd", ".nvram", ".log", ".scoreboard", ".plist", ".vbox-prev"}
_VM_NAMES = ("vmware", "vmmcores", "mkssandbox", "autoinst", "unattended", "desktop.ini")
_VM_FOLDERS = {"caches", "logs", "snapshots"}
# One slice, or the changes since a snapshot: nothing without the rest.
_VM_SLICE = re.compile(r"-([sf]\d{3}|\d{6}|flat|delta)\.vmdk$", re.IGNORECASE)
# Broad kind of a file by extension, for the "File types" view.
KINDS: dict[str, set[str]] = {
    "video": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".flv", ".ts", ".mts"},
    "audio": {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".wma", ".opus"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic",
              ".raw", ".cr2", ".nef", ".arw", ".dng", ".psd", ".svg"},
    "archive": {".zip", ".rar", ".7z", ".gz", ".tar", ".xz", ".bz2", ".zst", ".cab", ".tgz"},
    "disk": {".iso", ".vhdx", ".vhd", ".vmdk", ".vdi", ".img", ".ova", ".qcow2", ".wim"},
    "program": {".exe", ".dll", ".sys", ".msi", ".so", ".pyd", ".node", ".jar", ".apk"},
    "document": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".txt",
                 ".rtf", ".epub", ".md", ".csv"},
    "data": {".db", ".sqlite", ".mdb", ".accdb", ".ldb", ".pst", ".ost", ".bak", ".log",
             ".dat", ".bin", ".pak", ".gguf", ".safetensors", ".ckpt", ".pt", ".onnx"},
    "code": {".py", ".js", ".ts", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".json",
             ".xml", ".html", ".css", ".pyc", ".class", ".map"},
}


def kind_of(ext: str) -> str:
    return next((k for k, exts in KINDS.items() if ext.lower() in exts), "other")
# AppData folders that are Windows' own or hold many unrelated programs.
NOT_ORPHANS = {"microsoft", "packages", "programs", "temp", "google", "windowsapps", "npm"}


@dataclass
class Recommendation:
    id: str
    category: str
    safety: Safety
    action: Action
    title: str
    why: str
    size: int
    paths: list[str] = field(default_factory=list)
    commands: tuple = ()
    tool: str = ""
    permanent: bool = False
    question: str = ""  # asked for each item by the guided check
    expand: bool = False  # the guided check looks at what is inside `paths`
    process: str = ""  # program to close first (rules.Rule.process)


def measure(path: str, result: ScanResult | None = None) -> int:
    """Size of a file or directory, reusing the scan when it already knows."""
    if result is not None:
        k = key(path)
        if k in result.watched:
            return result.watched[k]
        node = result.find(path)
        if node is not None:
            return node.size
    try:
        if not os.path.isdir(path) or offline.is_link(path):
            return os.lstat(path).st_size
    except OSError:
        return 0
    return scan(path, max_depth=0).root.size


def _outermost(paths: Iterable[str]) -> list[str]:
    """`paths` without repetitions and without those inside another of them, which would be
    counted twice."""
    unique: dict[str, str] = {}
    for path in paths:
        unique.setdefault(key(path), path)
    return [p for k, p in unique.items() if not any(under(k, other) for other in unique)]


def _superseded(paths: list[str]) -> list[str]:
    """Of the paths named after a version, all but the newest of each folder."""
    folders: dict[str, list[tuple[tuple[int, ...], str]]] = {}
    for path in paths:
        folder, name = os.path.split(path)
        if re.fullmatch(r"\d+(\.\d+)*", name):
            folders.setdefault(key(folder), []).append((tuple(map(int, name.split("."))), path))
    return [path for versions in folders.values() for _v, path in sorted(versions)[:-1]]


def _from_rule(rule: Rule, result: ScanResult, others: list[dict],
               used: Callable[[str], bool] = lambda _path: False) -> Recommendation | None:
    """`others`: the variables of another Windows on the scanned drive (offline.py). `used`:
    what is not to be proposed because the running Windows uses it."""
    root = key(result.root.path)
    paths = [p for p in rule.resolve() if under(key(p), root)]  # only what was scanned
    process = rule.process
    if others and rule.action is not Action.GUIDE:  # commands act on the running Windows only
        process = process if paths else ""  # programs running here do not use those files
        paths += [p for env in others for p in rule.resolve(env) if under(key(p), root)]
    paths = [p for p in _outermost(paths) if not used(p)]  # C:\Windows is one for all users
    if rule.whole:
        paths = [p for p in paths if measure(p, result) >= WHOLE_MIN
                 and not actions.is_protected(p, ())]
    if rule.keep_newest:  # after the check on the size: a download cut short is not the newest
        paths = _superseded(paths)
    size = sum(measure(p, result) for p in paths)
    if rule.paths and not size:
        return None  # nothing of this kind on this machine
    return Recommendation(
        rule.id, rule.category, rule.safety, rule.action, pick(rule.title), pick(rule.why),
        size, paths, rule.commands, rule.tool, rule.permanent,
        question=pick(question(rule.id)), expand=not rule.whole, process=process,
    )


def _used_here(result: ScanResult, programs: Iterable) -> Callable[[str], bool]:
    """Tells what the running Windows uses on the drive of another one: people go on starting
    the programs and games of an old drive. Its signs: something was written there after the
    other Windows was last started; a program installed or started here, or a game, is inside."""
    root = key(result.root.path)
    since = offline.last_started(offline.drive_root(root)) + DAY
    here = [key(p) for p in (
        *(p.location for p in programs), *(g.path for g in games.installed_games()),
        *system.started_programs()) if p]
    here = [h for h in here if under(h, root)]

    def used(path: str) -> bool:
        k = key(path)
        try:
            return _look(path, result).mtime > since or any(
                h == k or under(h, k) or under(k, h) for h in here)
        except OSError:
            return True  # gone meanwhile

    return used


def _remove_windows(result: ScanResult, used: Callable[[str], bool]) -> Recommendation:
    """How to get rid of the whole other Windows on a drive: words, sizes and Disk Management.
    The user formats the volume, after copying what matters; WinDiskCleaner never does."""
    root = result.root.path
    size, kept = sum(measure(os.path.join(root, name)) for name in offline.MEMORY_FILES), []
    for node in result.root.children:
        name = node.name.lower()
        if name not in offline.WINDOWS_ROOTS and not name.startswith("$"):
            kept.append((node.size, node.name))
        elif name != "$recycle.bin":
            size += node.size
        if node.name in offline.PROGRAM_FOLDERS:
            for inner in filter(lambda n: used(n.path), node.children):
                size -= inner.size
                kept.append((inner.size, os.path.join(node.name, inner.name) + pick(
                    (" (used by this PC)", " (usato da questo PC)"))))
    kept.sort(reverse=True)
    lines = [f"• {name}  {fmt_size(n)}" for n, name in kept[:8]]
    if rest := kept[8:]:
        lines.append(pick(("• {n} smaller ones  {size}", "• altre {n} più piccole  {size}")).format(
            n=len(rest), size=fmt_size(sum(n for n, _name in rest))))
    last = offline.last_started(root)
    started = pick((", last started on {date}", ", avviato l'ultima volta il {date}")).format(
        date=fmt_date(last)) if last else ""
    return Recommendation(
        "other_windows_remove", "windows", Safety.CAUTION, Action.GUIDE,
        pick(("Remove this Windows completely", "Togliere del tutto questo Windows")),
        pick((
            "This drive holds a Windows that is not the one running now{started}. With its "
            "programs it takes about {size}. If you no longer need it:\n"
            "1. Copy to another drive what you want to keep, and install again elsewhere the "
            "programs you still use from there. Besides Windows and its programs, {drive} "
            "holds:\n{folders}\n"
            "2. Look for data kept by its programs too, such as databases in ProgramData and "
            "Program Files.\n"
            "3. Open Disk Management, right-click volume {drive} and choose Format. It erases "
            "everything on {drive} and cannot be undone.\n"
            "4. Leave the other partitions of that disk alone: this PC may start from one of them.\n"
            "5. If at power-on the PC asks which Windows to start, remove the old one in System "
            "Configuration (msconfig), Boot tab.\n"
            "WinDiskCleaner never formats anything.",
            "Questo disco contiene un Windows che non è quello in uso adesso{started}. Con i suoi "
            "programmi occupa circa {size}. Se non ti serve più:\n"
            "1. Copia su un altro disco ciò che vuoi tenere, e reinstalla altrove i programmi che "
            "usi ancora da lì. Oltre a Windows e ai suoi programmi, {drive} "
            "contiene:\n{folders}\n"
            "2. Controlla anche i dati tenuti dai suoi programmi, come i database in ProgramData e "
            "Program Files.\n"
            "3. Apri Gestione disco, fai clic destro sul volume {drive} e scegli Formatta. Cancella "
            "tutto ciò che c'è su {drive} e non si può annullare.\n"
            "4. Lascia stare le altre partizioni di quel disco: questo PC potrebbe avviarsi da una "
            "di quelle.\n"
            "5. Se all'accensione il PC chiede quale Windows avviare, togli quello vecchio da "
            "Configurazione di sistema (msconfig), scheda Opzioni di avvio.\n"
            "WinDiskCleaner non formatta mai niente.",
        )).format(started=started, size=fmt_size(size), drive=root.rstrip(os.sep),
                  folders="\n".join(lines)),
        size, tool=r"%WINDIR%\System32\diskmgmt.msc",
    )


def _look(path: str, result: ScanResult | None = None) -> FileInfo:
    """Size and last write of a file or folder. For a folder the last write of anything in it:
    its own date says little. Raises OSError if it is gone."""
    info = os.lstat(path)
    node = result.find(path) if result is not None else None
    if node is None and os.path.isdir(path) and not offline.is_link(path):
        node = scan(path, max_depth=0).root  # deeper than the scan tree
    if node is None:
        return FileInfo(info.st_size, info.st_mtime, path)
    return FileInfo(node.size, node.newest or info.st_mtime, path)


def _whose(path: str, others: list[dict], foreign: str) -> str:
    """Whether `path` is the user's own: "profile" inside a user's profile, except AppData and
    dot-folders; "drive" elsewhere on `foreign` (offline.foreign_root), where people keep files
    anywhere; "" for programs, games and Windows, and outside the profile on its own drive."""
    k = key(path)
    for profile in (os.environ.get("USERPROFILE", os.path.expanduser("~")),
                    *(env.get("USERPROFILE", "") for env in others)):
        profile = key(profile) if profile else ""
        if profile and under(k, profile):
            first = k[len(profile) + 1 :].split(os.sep)[0]
            return "" if first == "appdata" or first.startswith(".") else "profile"
    if not foreign or f"{os.sep}steamapps{os.sep}" in k:
        return ""
    first = k[len(key(foreign)):].lstrip(os.sep).split(os.sep)[0]
    programs = first in offline.PROGRAM_ROOTS or first == "users" or first.startswith(("$", "."))
    return "" if programs else "drive"


def _beside(folder: str, *exts: str) -> bool:
    """A file with one of these extensions is directly in `folder`."""
    try:
        with os.scandir(folder) as entries:
            return any(e.name.lower().endswith(exts) for e in entries)
    except OSError:
        return False


def _machine_folder(path: str) -> str:
    """Folder of the machine a virtual disk belongs to (VirtualBox: also its snapshots)."""
    folder = os.path.dirname(path)
    return os.path.dirname(folder) if os.path.basename(folder).lower() == "snapshots" else folder


def vm_folders(result: ScanResult) -> list[FileInfo]:
    """Folders that are one whole virtual machine and nothing else, with size and last use.
    One of its files alone is useless, and without it the machine no longer starts."""
    folders = {key(d): d for d in (_machine_folder(f.path) for f in result.big_files
                                   if os.path.splitext(f.path)[1].lower() in _VM_BIG)}

    def part(entry: os.DirEntry) -> bool:
        name = entry.name.lower()
        if entry.is_dir():
            return name in _VM_FOLDERS or name.endswith(".lck")
        return os.path.splitext(name)[1] in _VM_BIG | _VM_SMALL or name.startswith(_VM_NAMES)

    found = []
    for folder in folders.values():
        try:
            with os.scandir(folder) as listing:
                entries = list(listing)
            machines = sum(e.name.lower().endswith(_VM_SETUP) for e in entries)
            if machines == 1 and all(part(e) for e in entries):  # not the user's other files too
                found.append(_look(folder, result))
        except OSError:
            continue
    return found


def _group(rec_id: str, category: str, safety: Safety, title, why, files: list[FileInfo]):
    if not files:
        return None
    files.sort(reverse=True)
    return Recommendation(
        rec_id, category, safety, Action.REVIEW, pick(title), pick(why),
        sum(f.size for f in files), [f.path for f in files],
        question=pick(question(rec_id)),
    )


def _archive(result: ScanResult, now: float, old_days: int, others: list[dict]) -> list[Recommendation | None]:
    """The user's own big files: kept twice, no longer needed, or better on another drive."""
    foreign = offline.foreign_root(result.root.path)
    category = "files" if foreign else "archive"
    machines = vm_folders(result)
    inside = [key(vm.path) for vm in machines]
    vms = [vm for vm in machines if vm.size >= ARCHIVE_MIN and _whose(vm.path, others, foreign)]
    mine, twins, installers, videos, old = [], [], [], [], []
    for f in result.big_files:
        k, whose = key(f.path), _whose(f.path, others, foreign)
        if not whose or any(under(k, vm) for vm in inside):
            continue
        mine.append(f)
        stem, ext = os.path.splitext(f.path)
        ext = ext.lower()
        age_days = (now - f.mtime) / DAY
        if whose == "profile":
            setup = age_days > 90 and "downloads" in k.split(os.sep)
        else:  # anywhere on the drive: only big and old ones, and never a program's own exe
            setup = age_days > 365 and f.size >= ARCHIVE_MIN and not (
                ext == ".exe" and _beside(os.path.dirname(f.path), ".dll"))
        if ext in PACKED and os.path.isdir(stem):
            twins.append(f)
        elif ext in INSTALLER and setup:
            installers.append(f)
        elif f.size < ARCHIVE_MIN:
            continue
        elif ext in _VM_BIG or ext == ".iso" and whose == "profile":
            # Part of a machine that is not alone in its folder: neither whole nor in pieces.
            if ext in _VM_BIG - DISK_IMAGE or _VM_SLICE.search(k) \
                    or _beside(_machine_folder(f.path), *_VM_SETUP):
                continue
            vms.append(f)
        elif whose == "profile" and ext in VIDEO:  # elsewhere it is often the only backup
            videos.append(f)
        elif age_days > old_days and (
                whose == "profile" or kind_of(ext) in ("archive", "document")):  # not game data
            old.append(f)
    return [
        _copies(mine),
        _group(
            "archive_twins", category, Safety.CAUTION,
            ("Archives already extracted next to them", "Archivi già estratti accanto"),
            (
                "A folder with the same name sits beside each of these archives, so the "
                "content is probably stored twice. Check, then delete one of the two.",
                "Accanto a ognuno di questi archivi c'è una cartella con lo stesso nome, quindi "
                "il contenuto è probabilmente salvato due volte. Verifica, poi elimina uno dei due.",
            ),
            twins,
        ),
        _group(
            "old_installers", category, Safety.CAUTION,
            ("Old installers and ISO images", "Vecchi installer e immagini ISO") if foreign
            else ("Old installers in Downloads", "Vecchi installer in Download"),
            (
                "Setup files and disc images not touched for more than a year (three months in "
                "Downloads). Newer versions are usually online: keep the ones you could not "
                "download again.",
                "File di installazione e immagini disco non toccati da più di un anno (tre mesi in "
                "Download). In rete di solito ci sono versioni più recenti: tieni quelli che non "
                "potresti riscaricare.",
            ) if foreign else (
                "Setup files downloaded more than three months ago. The programs are already "
                "installed and newer versions are online.",
                "File di installazione scaricati più di tre mesi fa. I programmi sono già "
                "installati e in rete ci sono versioni più recenti.",
            ),
            installers,
        ),
        _group(
            "archive_videos", category, Safety.ARCHIVE,
            ("Large videos and recordings", "Video e registrazioni grandi"),
            (
                "Big media files rarely need a fast drive: a slower or external one is enough.",
                "I file multimediali grandi raramente hanno bisogno di un disco veloce: ne basta "
                "uno più lento o esterno.",
            ),
            videos,
        ),
        _group(
            "archive_vms", category, Safety.ARCHIVE,
            ("Virtual machines and disk images", "Macchine virtuali e immagini disco"),
            (
                "Each folder is one whole virtual machine: disks, memory and settings together. "
                "Single files are disk images with no machine beside them. After moving a machine, "
                "reopen it from its new place. To keep an idle one where it is, compress it from "
                "the Compress tab instead.",
                "Ogni cartella è una macchina virtuale intera: dischi, memoria e impostazioni "
                "insieme. I file singoli sono immagini disco senza una macchina accanto. Dopo aver "
                "spostato una macchina, riaprila dalla nuova posizione. Per tenerne una ferma dov'è, "
                "comprimila invece dalla scheda Comprimi.",
            ),
            vms,
        ),
        _group(
            "archive_old", category, Safety.ARCHIVE,
            ("Large archives and documents not modified for two years",
             "Archivi e documenti grandi non modificati da due anni") if foreign
            else ("Large files not modified for two years", "File grandi non modificati da due anni"),
            (
                "Based on the modification date: Windows refreshes the access date too often "
                "for it to be meaningful.",
                "In base alla data di modifica: Windows aggiorna la data di accesso troppo "
                "spesso perché sia significativa.",
            ),
            old,
        ),
    ]


def _copies(files: list[FileInfo]) -> Recommendation | None:
    """Files of the same name and size on the scanned drive are probably copies. Only reading
    them can tell: this points at the Duplicates tab, which does."""
    same = Counter((os.path.basename(f.path).lower(), f.size) for f in files)
    groups = {size_of: n for size_of, n in same.items() if n > 1}
    wasted = sum(size * (n - 1) for (_name, size), n in groups.items())
    if wasted < COPIES_MIN:
        return None
    return Recommendation(
        "same_drive_copies", "files", Safety.CAUTION, Action.GUIDE,
        pick(("Probable copies on this drive", "Probabili copie su questo disco")),
        pick((
            "{n:,} of your files have at least one more copy, with the same name and size, on "
            "this same drive: removing the extra ones would free about this much. The Duplicates "
            "tab compares their content; there a right click ticks all the copies in one folder. "
            "Copies on other drives do not count: they may be your backup.",
            "{n:,} dei tuoi file hanno almeno un'altra copia, con lo stesso nome e la stessa "
            "dimensione, su questo stesso disco: togliendo quelle in più si libererebbe circa "
            "questo spazio. La scheda Duplicati ne confronta il contenuto; lì il tasto destro "
            "seleziona tutte le copie in una cartella. Le copie su altri dischi non contano: "
            "possono essere il tuo backup.",
        )).format(n=len(groups)),
        wasted, tool="tab:dups",
    )


def is_build_output(path: str) -> bool:
    """The folder's name is a known build/dependency folder and its project file is beside it."""
    markers = MARKERS.get(os.path.basename(path).lower())
    if markers is None:
        return False
    parent = os.path.dirname(path)
    return not markers or any(glob.glob(os.path.join(glob.escape(parent), m)) for m in markers)


def _idle_projects(result: ScanResult, now: float, others: list[dict]) -> Recommendation | None:
    # ponytail: "idle" = nothing written inside the regenerable folder itself for 6 months.
    # Looking at the surrounding project's own files would be more exact.
    idle = [
        n for n in result.named
        if n.size >= IDLE_PROJECT_MIN and _whose(n.path, others, "")
        and (now - n.newest) / DAY > IDLE_PROJECT_DAYS and is_build_output(n.path)
    ]
    if not idle:
        return None
    idle.sort(key=lambda n: -n.size)
    return Recommendation(
        "idle_projects", "projects", Safety.CAUTION, Action.REVIEW,
        pick(("Rebuildable folders in idle projects", "Cartelle rigenerabili in progetti fermi")),
        pick((
            "Dependencies and build output (node_modules, .venv, build…) untouched for six "
            "months. The project's own tools recreate them: npm install, uv sync, a new build.",
            "Dipendenze e output di build (node_modules, .venv, build…) non toccati da sei mesi. "
            "Gli strumenti del progetto li ricreano: npm install, uv sync, una nuova build.",
        )),
        sum(n.size for n in idle), [n.path for n in idle],
        question=pick(question("idle_projects")),
    )


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _orphans(result: ScanResult, programs: Iterable, covered: list[str]) -> Recommendation | None:
    names = [f"{p.name} {p.publisher}" for p in programs]
    if not names:
        return None  # nothing to compare against: every folder would look orphaned
    # Microsoft Store apps are not in the Uninstall registry: their package folders name them.
    store = result.find(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Packages"))
    names += [child.name for child in store.children] if store else []
    haystack = "|".join(_norm(n) for n in names)
    tokens = {t for n in names for t in re.split(r"[^a-z0-9]+", n.lower()) if len(t) >= 4}
    found = []
    for var in ("LOCALAPPDATA", "APPDATA"):
        base = result.find(os.environ.get(var, ""))
        for child in base.children if base else ():
            n = _norm(child.name)
            if child.size < ORPHAN_MIN or len(n) < 3 or child.name.lower() in NOT_ORPHANS:
                continue
            k = key(child.path)
            if any(c == k or under(c, k) for c in covered):
                continue  # a catalogue rule already explains this folder
            if n in haystack or any(t in n for t in tokens):
                continue
            found.append(child)
    if not found:
        return None
    found.sort(key=lambda n: -n.size)
    return Recommendation(
        "appdata_orphans", "apps", Safety.CAUTION, Action.REVIEW,
        pick(("AppData folders with no matching program", "Cartelle AppData senza programma")),
        pick((
            "No installed program with a similar name was found. They may be leftovers of "
            "uninstalled software, or belong to portable tools: check before deleting.",
            "Non è stato trovato un programma installato con nome simile. Possono essere "
            "residui di software disinstallato o appartenere a strumenti portable: verifica "
            "prima di eliminare.",
        )),
        sum(n.size for n in found), [n.path for n in found],
        question=pick(question("appdata_orphans")),
    )


def _appdata_nodes(result: ScanResult, levels: int, others: list[dict]):
    """Nodes of the scan tree up to `levels` below %LOCALAPPDATA% and %APPDATA%."""
    for env, var in ((e, v) for e in (os.environ, *others) for v in ("LOCALAPPDATA", "APPDATA")):
        base = result.find(env.get(var, "") or "\0")
        stack = [(base, 0)] if base else []
        while stack:
            node, depth = stack.pop()
            yield node
            if depth < levels:
                stack += [(child, depth + 1) for child in node.children]


def _subdirs(path: str) -> list[str]:
    """Names of the folders directly in `path`, read from disk: when the whole drive is
    scanned, the tree keeps only six levels and AppData sits at level four."""
    try:
        with os.scandir(path) as entries:
            return [e.name for e in entries if e.is_dir(follow_symlinks=False)]
    except OSError:
        return []


# Inside a Chromium-style profile (Electron apps, WebView2): caches only, never site data.
_APP_CACHES = ("Cache", "Code Cache", "GPUCache", "DawnCache", "DawnGraphiteCache",
               "DawnWebGPUCache", "GrShaderCache", "GraphiteDawnCache", "ShaderCache",
               r"Service Worker\CacheStorage", r"Service Worker\ScriptCache",
               r"Crashpad\reports")


def _app_caches(result: ScanResult, covered: list[str],
                others: list[dict]) -> Recommendation | None:
    """Web caches of Electron and WebView2 apps (Discord, WhatsApp, VS Code forks, new
    Outlook…), recognised by their layout rather than by name: a folder holding both
    "Code Cache" and "Cache" or "GPUCache"."""
    found, owners = [], set()
    for node in _appdata_nodes(result, 3, others):
        names = {name.lower() for name in _subdirs(node.path)}
        if "code cache" not in names or not names & {"cache", "gpucache"}:
            continue
        for sub in _APP_CACHES:
            path = os.path.join(node.path, sub)
            k = key(path)
            if os.path.isdir(path) and not any(c == k or under(k, c) or under(c, k)
                                               for c in covered):
                found.append(path)
                owners.add(node.name + ".exe")  # usually the app's folder and exe share a name
    sizes = {p: measure(p, result) for p in found}
    found = [p for p in found if sizes[p]]
    if not found:
        return None
    found.sort(key=lambda p: -sizes[p])
    return Recommendation(
        "app_caches", "apps", Safety.SAFE, Action.DELETE,
        pick(("Caches of desktop apps (Electron, WebView2)",
              "Cache delle app desktop (Electron, WebView2)")),
        pick((
            "Many desktop apps are web pages in a frame (Discord, WhatsApp, Teams, Postman, "
            "VS Code forks…) and keep the same caches as a browser. Rebuilt at the next "
            "start; chats, logins and settings are not touched. Close those apps first: "
            "files in use are skipped.",
            "Molte app desktop sono pagine web in una cornice (Discord, WhatsApp, Teams, "
            "Postman, fork di VS Code…) e tengono le stesse cache di un browser. Si ricreano "
            "al prossimo avvio; chat, accessi e impostazioni non vengono toccati. Chiudi prima "
            "quelle app: i file in uso vengono saltati.",
        )),
        sum(sizes[p] for p in found), found, question=pick(question("app_caches")), expand=True,
        # Files of another Windows are not in use by the programs running here.
        process="" if others else "|".join(sorted(owners)),
    )


_SQUIRREL = re.compile(r"^app-(\d+(?:\.\d+)*)$", re.IGNORECASE)
_JETBRAINS = re.compile(r"^([A-Za-z]+?)(\d{4})\.(\d+)$")


def _old_versions(result: ScanResult, others: list[dict]) -> Recommendation | None:
    """Older side-by-side versions a program keeps after updating itself: Squirrel apps
    (`app-1.2.3` folders next to Update.exe) and JetBrains IDE folders of past years."""
    old = []
    for node in _appdata_nodes(result, 2, others):
        groups: dict[str, list[tuple[tuple[int, ...], str]]] = {}
        # Squirrel keeps Update.exe beside the versions; some apps a launcher named after
        # the folder (Gemini\Gemini.exe) instead.
        launcher = any(os.path.isfile(os.path.join(node.path, exe))
                       for exe in ("Update.exe", node.name + ".exe"))
        if launcher:
            for name in _subdirs(node.path):
                match = _SQUIRREL.match(name)
                if match:
                    version = tuple(int(n) for n in match[1].split("."))
                    groups.setdefault("squirrel", []).append(
                        (version, os.path.join(node.path, name)))
        if node.name.lower() == "jetbrains":
            for name in _subdirs(node.path):
                match = _JETBRAINS.match(name)
                if match:
                    version = (int(match[2]), int(match[3]))
                    groups.setdefault(match[1].lower(), []).append(
                        (version, os.path.join(node.path, name)))
        for versions in groups.values():
            versions.sort()
            old += [path for _v, path in versions[:-1]]  # the newest stays
    if not old:
        return None
    sizes = {p: measure(p, result) for p in old}
    old.sort(key=lambda p: -sizes[p])
    return Recommendation(
        "old_versions", "apps", Safety.CAUTION, Action.REVIEW,
        pick(("Old versions kept after updates", "Versioni vecchie tenute dopo gli aggiornamenti")),
        pick((
            "Some programs install each update next to the previous one (Squirrel apps such "
            "as Discord or Postman) or leave the settings of past IDE versions (JetBrains). "
            "The newest version is never proposed. Close the program first.",
            "Alcuni programmi installano ogni aggiornamento accanto al precedente (app "
            "Squirrel come Discord o Postman) o lasciano le impostazioni delle versioni "
            "passate dell'IDE (JetBrains). La versione più recente non viene mai proposta. "
            "Chiudi prima il programma.",
        )),
        sum(sizes.values()), old, question=pick(question("old_versions")),
    )


def _community(result: ScanResult, covered: list[str],
               others: list[dict]) -> Recommendation | None:
    """Folders from an imported winapp2.ini: suggestions to check one by one."""
    root = key(result.root.path)
    windirs = [key(e.get("WINDIR", r"C:\Windows")) for e in (os.environ, *others)]
    found = []
    for _name, folder in (pair for env in (None, *others) for pair in winapp2.load(env)):
        k = key(folder)
        if not under(k, root) or any(under(k, w) for w in windirs) or actions.is_protected(folder, ()):
            continue
        if any(c == k or under(k, c) or under(c, k) for c in covered):
            continue  # the catalogue already explains it, with a better text
        found.append(folder)
    sizes = {p: measure(p, result) for p in dict.fromkeys(found)}
    found = sorted((p for p in sizes if sizes[p]), key=lambda p: -sizes[p])
    if not found:
        return None
    return Recommendation(
        "winapp2", "apps", Safety.CAUTION, Action.REVIEW,
        pick(("Community cleaning rules (winapp2.ini)", "Regole della community (winapp2.ini)")),
        pick((
            "Folders that the winapp2.ini you imported describes as caches, logs or temporary "
            "files. Those rules are written by volunteers and not checked by WinDiskCleaner: look "
            "at each folder before deleting it, and close its program first.",
            "Cartelle che il winapp2.ini importato descrive come cache, log o file temporanei. "
            "Quelle regole sono scritte da volontari e non sono verificate da WinDiskCleaner: guarda "
            "ogni cartella prima di eliminarla e chiudi prima il suo programma.",
        )),
        sum(sizes[p] for p in found), found, question=pick(question("winapp2")),
    )


# Words that say nothing about which program a folder belongs to.
_FILLER = {"x64", "x86", "64bit", "32bit", "bit", "version", "for", "windows", "the", "and",
           "edition", "update", "setup", "installer", "portable", "beta", "preview"}


def _core(name: str) -> str:
    """Program name without versions, architecture and filler: "Postman x64 9.31.0" -> postman."""
    name = re.sub(r"\(.*?\)", " ", name.lower())
    words = [w for w in re.split(r"[^a-z0-9]+", name) if w and w not in _FILLER
             and not any(c.isdigit() for c in w)]
    return "".join(words)


def _belongs(folder: str, core: str) -> bool:
    n = _norm(folder)
    if len(n) < 4 or len(core) < 4:
        return False
    return n == core or core.startswith(n) and len(n) >= 5 or n.startswith(core)


def _publisher(program) -> str:
    words = program.publisher.split()
    return _norm(words[0]) if words else ""


def _cores(program) -> set[str]:
    """The program's core name, also without its publisher: "Microsoft Teams" is "teams" too."""
    core, publisher = _core(program.name), _publisher(program)
    return {core, core[len(publisher):]} if publisher and core.startswith(publisher) else {core}


def leftovers(program, installed: Iterable, exclude: Iterable[str] = ()) -> Recommendation | None:
    """Folders a removed program left in AppData, LocalLow and ProgramData (Revo-style).

    Only call it once the program is gone from `installed`: before that the folders are its
    live data. A folder that also fits a program still installed is never proposed.
    """
    core = _core(program.name)
    others = {c for p in installed if p.name != program.name for c in _cores(p)}
    # Another version is still installed (PyCharm 2025.1 removed, 2025.2 kept): only
    # folders carrying the removed version's own number qualify.
    version = "".join(re.findall(r"\d+", program.name)) if core in others else ""
    publisher = _publisher(program)
    profile = os.environ.get("USERPROFILE", "")
    bases = [os.environ.get(v, "") for v in ("LOCALAPPDATA", "APPDATA", "PROGRAMDATA")]
    bases += [os.path.join(profile, "AppData", "LocalLow")] if profile else []
    bases = [b for b in bases if b and os.path.isdir(b)]
    found: list[str] = []

    # "Microsoft Teams classic" also matches a folder called "Teams".
    cores = _cores(program)

    def consider(path: str) -> None:
        name = os.path.basename(path)
        if not any(_belongs(name, c) for c in cores):
            return
        if any(_belongs(name, o) for o in others if o != core):
            return
        if core in others and (not version or "".join(re.findall(r"\d+", name)) != version):
            return
        found.append(path)

    def folders(path: str) -> list[os.DirEntry]:
        try:
            with os.scandir(path) as entries:
                return [e for e in entries if e.is_dir(follow_symlinks=False)
                        and not e.is_symlink()]
        except OSError:
            return []

    for base in bases:
        for entry in folders(base):
            if len(publisher) >= 4 and _norm(entry.name) == publisher != core:
                # e.g. %APPDATA%\JetBrains\PyCharm2025.1: look one level down
                for sub in folders(entry.path):
                    consider(sub.path)
                continue
            if entry.name.lower() not in NOT_ORPHANS:
                consider(entry.path)
    location = os.path.normpath(program.location) if program.location else ""
    # An InstallLocation that is a base folder (or holds one) would mean "everything".
    broad = [key(b) for b in bases + [profile] if b]
    if location and os.path.isdir(location) \
            and any(_belongs(os.path.basename(location), c) for c in cores) \
            and not any(key(location) == b or under(b, key(location)) for b in broad):
        found.append(location)
    keys = [key(p) for p in exclude]
    found = sorted({p for p in found if not actions.is_protected(p, keys)})
    if not found:
        return None
    sizes = {p: measure(p) for p in found}
    return Recommendation(
        "leftovers", "apps", Safety.CAUTION, Action.REVIEW,
        pick(("Leftovers of {name}", "Residui di {name}")).format(name=program.name),
        pick((
            "Folders with this program's name, still there after its uninstaller ran. "
            "They usually hold settings, caches and logs. Keep them if you plan to "
            "reinstall and want your settings back.",
            "Cartelle con il nome di questo programma, rimaste dopo la disinstallazione. Di "
            "solito contengono impostazioni, cache e log. Tienile se pensi di reinstallarlo "
            "e vuoi ritrovare le impostazioni.",
        )),
        sum(sizes.values()), sorted(found, key=lambda p: -sizes[p]),
        question=pick(question("leftovers")),
    )


def build(
    result: ScanResult,
    *,
    rules: Iterable[Rule] = RULES,
    programs: Iterable = (),
    now: float | None = None,
    old_days: int = OLD_DAYS,
    exclude: Iterable[str] = (),
) -> list[Recommendation]:
    """All recommendations for a scan, biggest first. Nothing under `exclude` is proposed."""
    now = time.time() if now is None else now
    others = offline.environments(result.root.path)
    drive = offline.drive_root(result.root.path)
    rules = [*rules, *([recycle_bin(drive)] if drive else [])]
    recs = [_from_rule(rule, result, others) for rule in rules]
    if others:
        used = _used_here(result, programs)
        recs += [_from_rule(rule, result, others, used) for rule in OFFLINE_RULES]
        if key(result.root.path) == key(drive):
            recs.append(_remove_windows(result, used))
    recs = [r for r in recs if r and (r.id != "recycle_bin" or r.size > 1024)]  # just desktop.ini
    covered = [key(p) for r in recs for p in r.paths]
    recs += _archive(result, now, old_days, others)
    # Not _orphans for another Windows: its list of installed programs is not readable here.
    recs += [_idle_projects(result, now, others), _orphans(result, programs, covered),
             _app_caches(result, covered, others), _old_versions(result, others),
             _community(result, covered, others)]
    keys = [key(p) for p in exclude]
    recs = [_without(r, keys, result) for r in recs if r]
    return sorted((r for r in recs if r), key=lambda r: -r.size)


def _without(rec: Recommendation, keys: list[str], result: ScanResult) -> Recommendation | None:
    """`rec` minus the paths the user excluded; None if nothing is left of it.

    A folder that is emptied item by item (rec.expand) stays when an exclusion lies inside
    it: only the item holding the exclusion is left alone, by actions.delete too."""
    kept, spared = [], set()
    for path in rec.paths:
        k = key(path)
        if any(k == e or under(k, e) for e in keys):
            continue
        inside = [e for e in keys if under(e, k)]
        if inside and not rec.expand:
            continue  # removing it whole would take the exclusion along
        kept.append(path)
        spared |= {os.path.join(path, e[len(k) + 1:].split(os.sep)[0]) for e in inside}
    if len(kept) == len(rec.paths) and not spared:
        return rec
    if not kept:
        return None
    total = sum(measure(p, result) for p in kept) - sum(measure(p, result) for p in spared)
    rec.paths, rec.size = kept, max(0, total)
    return rec


def review_items(rec: Recommendation, result: ScanResult | None = None) -> list[FileInfo]:
    """What the guided check asks about, biggest first: the items themselves, or for a
    catalogue folder (rec.expand) what it contains."""
    targets = actions.preview(rec.paths) if rec.expand else rec.paths
    skip = actions.excluded()
    targets = [t for t in targets if not actions.excluded_hit(key(t), skip)]
    items = []
    for path in targets:
        try:
            items.append(_look(path, result))
        except OSError:
            continue  # gone since the scan
    return sorted(items, reverse=True)
