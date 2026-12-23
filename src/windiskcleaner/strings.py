"""UI strings, English and Italian. Rule texts live next to each rule in rules.py."""

from __future__ import annotations

import os
import sys
from datetime import datetime

LANG: str | None = None  # resolved on first use; tests may set it


def language() -> str:
    global LANG
    if LANG is None:
        LANG = os.environ.get("WINDISKCLEANER_LANG", "")
        if LANG not in ("en", "it"):
            LANG = "en"
            if sys.platform == "win32":
                import ctypes

                # primary language id 0x10 = Italian
                if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x10:
                    LANG = "it"
    return LANG


def pick(text: str | tuple[str, str]) -> str:
    """Choose from an (english, italian) pair; a plain string is language-neutral."""
    if isinstance(text, str):
        return text
    return text[1] if language() == "it" else text[0]


def tr(name: str, /, **kw) -> str:
    text = pick(S[name])
    return text.format(**kw) if kw else text


DATE = "%d-%m-%Y"  # every date the user sees, in both languages


def fmt_date(timestamp: float) -> str:
    """DD-MM-YYYY, or "" for dates Windows cannot convert (before 1970, damaged files)."""
    try:
        return datetime.fromtimestamp(timestamp).strftime(DATE)
    except (OSError, OverflowError, ValueError):
        return ""


def fmt_stamp(text: str) -> str:
    """An ISO date or date-time as stored in our files ("2026-11-10T16:23:11", or the
    registry's "20261110") shown as DD-MM-YYYY [HH:MM:SS]; anything else as it is."""
    for pattern, shown in (("%Y-%m-%dT%H:%M:%S", DATE + " %H:%M:%S"), ("%Y%m%d", DATE)):
        try:
            return datetime.strptime(text, pattern).strftime(shown)
        except (TypeError, ValueError):
            continue
    return text or ""


def fmt_size(n: int) -> str:
    for unit, scale in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= scale:
            return f"{n / scale:.1f} {unit}"
    return f"{n} B"


S: dict[str, tuple[str, str]] = {
    # window
    "ui.scan": ("Scan", "Analizza"),
    "ui.cancel": ("Cancel", "Annulla"),
    "ui.folder": ("Choose folder…", "Scegli cartella…"),
    "ui.ready": ("Pick a drive and press Scan.", "Scegli un disco e premi Analizza."),
    "ui.scanning": ("Scanning… {n:,} files — {path}", "Analisi… {n:,} file — {path}"),
    "ui.cancelled": ("Scan cancelled.", "Analisi annullata."),
    "ui.failed": ("Operation failed: {err}", "Operazione fallita: {err}"),
    "ui.done": (
        "{size} in {files:,} files, {secs:.0f} s. {denied:,} items could not be read "
        "(run as administrator to include them).",
        "{size} in {files:,} file, {secs:.0f} s. {denied:,} elementi non leggibili "
        "(esegui come amministratore per includerli).",
    ),
    "ui.file": ("File", "File"),
    "ui.export_json": ("Export report as JSON…", "Esporta rapporto JSON…"),
    "ui.export_html": ("Export report as HTML…", "Esporta rapporto HTML…"),
    "ui.no_scan": ("Run a scan first.", "Esegui prima un'analisi."),
    # tabs
    "tab.overview": ("Overview", "Panoramica"),
    "tab.advice": ("Advice", "Consigli"),
    "tab.big": ("Largest files", "File grandi"),
    "tab.old": ("Old files", "File vecchi"),
    "tab.programs": ("Programs", "Programmi"),
    "tab.system": ("System", "Sistema"),
    "tab.archive": ("Archive", "Archivio"),
    "tab.dups": ("Duplicates", "Duplicati"),
    "tab.compress": ("Compress", "Comprimi"),
    "tab.games": ("Games", "Giochi"),
    "games.hint": (
        "Games installed with Steam or Epic, as the launchers record them. Uninstall goes "
        "through the launcher. To move a game to another drive use the launcher's own "
        "option (Steam: Properties → Installed files → Move install folder). Compress "
        "often saves a lot on games.",
        "Giochi installati con Steam o Epic, come li registrano i launcher. La "
        "disinstallazione passa dal launcher. Per spostare un gioco su un altro disco usa "
        "l'opzione del launcher (Steam: Proprietà → File installati → Sposta cartella di "
        "installazione). Comprimere spesso fa risparmiare molto sui giochi.",
    ),
    "games.launcher": ("Launcher", "Launcher"),
    "games.played": ("Last played", "Ultima partita"),
    "games.never": ("never / unknown", "mai / sconosciuta"),
    "games.confirm": (
        "Ask {launcher} to uninstall “{name}”? {launcher} will ask you to confirm.",
        "Chiedere a {launcher} di disinstallare “{name}”? {launcher} ti chiederà conferma.",
    ),
    "tab.types": ("File types", "Tipi di file"),
    "col.ext": ("Extension", "Estensione"),
    "types.hint": (
        "Space taken by each kind of file in the scanned folder, then by each extension.",
        "Spazio occupato da ogni tipo di file nella cartella analizzata, poi per estensione.",
    ),
    "types.none": ("(no extension)", "(senza estensione)"),
    "kind.file.video": ("Video", "Video"),
    "kind.file.audio": ("Audio", "Audio"),
    "kind.file.image": ("Images", "Immagini"),
    "kind.file.archive": ("Archives", "Archivi"),
    "kind.file.disk": ("Disk images and virtual disks", "Immagini disco e dischi virtuali"),
    "kind.file.program": ("Programs and libraries", "Programmi e librerie"),
    "kind.file.document": ("Documents", "Documenti"),
    "kind.file.data": ("Databases, models and data", "Database, modelli e dati"),
    "kind.file.code": ("Source code", "Codice sorgente"),
    "kind.file.other": ("Other", "Altro"),
    "ui.treemap": ("Treemap view", "Vista a riquadri"),
    "ui.pie": ("Pie view", "Vista a torta"),
    "ui.export_csv": ("Export folders and files as CSV…", "Esporta cartelle e file in CSV…"),
    "ui.filter": (
        "Filter: words to find, and/or a size like >500mb or <2gb",
        "Filtro: parole da cercare e/o una dimensione come >500mb o <2gb",
    ),
    "tab.growth": ("What changed", "Cosa è cambiato"),
    "grow.none": (
        "Nothing to compare yet: the next scan of this folder will show what grew or shrank "
        "since this one.",
        "Ancora niente da confrontare: la prossima scansione di questa cartella mostrerà cosa "
        "è cresciuto o diminuito da questa.",
    ),
    "grow.summary": (
        "Compared with the scan of {when}: {before} → {after} ({change}). Below, the folders "
        "where the change happened. Double-click to open one.",
        "Rispetto alla scansione del {when}: {before} → {after} ({change}). Sotto, le "
        "cartelle dove è avvenuto il cambiamento. Doppio clic per aprirne una.",
    ),
    "grow.before": ("Before", "Prima"),
    "grow.after": ("Now", "Adesso"),
    "grow.change": ("Change", "Differenza"),
    "col.on_disk": ("On disk", "Su disco"),
    "col.estimate": ("Estimated saving", "Risparmio stimato"),
    "cmp.hint": (
        "Windows can store folders compressed and open them as usual (NTFS compression, the "
        "same as “compact.exe”). Nothing is deleted. Best for programs, SDKs and games: "
        "files that are read a lot and rarely changed. Files a program rewrites go back to "
        "normal size. Undo with Decompress or from the Deleted files tab. Program Files "
        "needs WinDiskCleaner started as administrator. Virtual machines idle for six months are "
        "listed too: decompress one here before starting it again, or Windows does it all at once "
        "when it opens and the machine seems frozen. Select more folders with Ctrl or Shift. "
        "The estimate is for XPRESS 8K.",
        "Windows può tenere le cartelle compresse e aprirle come sempre (compressione NTFS, "
        "la stessa di “compact.exe”). Non si elimina niente. Ideale per programmi, SDK e "
        "giochi: file letti spesso e cambiati di rado. I file che un programma riscrive "
        "tornano a dimensione normale. Si annulla con Decomprimi o dalla scheda File "
        "eliminati. Programmi (Program Files) richiede WinDiskCleaner avviato come amministratore. "
        "Ci sono anche le macchine virtuali ferme da sei mesi: prima di riaccenderne una "
        "decomprimila da qui, altrimenti Windows lo fa tutto in una volta all'apertura e la "
        "macchina sembra bloccata. Seleziona più cartelle con Ctrl o Maiusc. La stima vale per "
        "XPRESS 8K.",
    ),
    "cmp.algo": ("Method", "Metodo"),
    "cmp.algo.XPRESS4K": ("XPRESS 4K (fastest)", "XPRESS 4K (più veloce)"),
    "cmp.algo.XPRESS8K": ("XPRESS 8K (balanced)", "XPRESS 8K (bilanciato)"),
    "cmp.algo.XPRESS16K": ("XPRESS 16K", "XPRESS 16K"),
    "cmp.algo.LZX": ("LZX (smallest, for rarely used folders)",
                     "LZX (più compatto, per cartelle usate di rado)"),
    "cmp.add": ("Add folder…", "Aggiungi cartella…"),
    "cmp.estimate": ("Estimate", "Stima"),
    "cmp.compress": ("Compress…", "Comprimi…"),
    "cmp.uncompress": ("Decompress…", "Decomprimi…"),
    "cmp.estimated": ("about {size} ({pct:.0%})", "circa {size} ({pct:.0%})"),
    "cmp.confirm": (
        "Compress with {algo}?\n\n{path}\n\nNothing is deleted. Close the programs that use "
        "these files first. Big folders can take hours: Cancel stops, and what is already "
        "compressed stays so.",
        "Comprimere con {algo}?\n\n{path}\n\nNon si elimina niente. Chiudi prima i programmi "
        "che usano questi file. Le cartelle grandi possono richiedere ore: Annulla ferma il "
        "lavoro, e ciò che è già compresso resta compresso.",
    ),
    "cmp.un_confirm": (
        "Decompress? It will take its full size again.\n\n{path}",
        "Decomprimere? Tornerà a occupare tutto il suo spazio.\n\n{path}",
    ),
    "cmp.progress": ("Folder {i:,} of {n:,} — {path}", "Cartella {i:,} di {n:,} — {path}"),
    "cmp.done": ("Saved {size} on disk.", "Risparmiati {size} su disco."),
    "cmp.undone": ("Decompressed: {size} more on disk.",
                   "Decompressa: {size} in più su disco."),
    "file.compress": ("Compress (NTFS)…", "Comprimi (NTFS)…"),
    "file.rescan": ("Scan this folder again", "Analizza di nuovo questa cartella"),
    "log.mode.compressed": ("Compressed in place", "Compresso sul posto"),
    # overview
    "ui.up": ("⬆ Up", "⬆ Su"),
    "ui.files_here": ("(files in this folder)", "(file in questa cartella)"),
    "ui.unscanned": ("(not scanned / system reserved)", "(non analizzato / riservato)"),
    "ui.free": ("(free space)", "(spazio libero)"),
    "ui.other": ("(other)", "(altro)"),
    "col.name": ("Name", "Nome"),
    "col.size": ("Size", "Dimensione"),
    "col.share": ("Share", "Quota"),
    "col.files": ("Files", "File"),
    "col.modified": ("Modified", "Modificato"),
    "col.path": ("Path", "Percorso"),
    "col.publisher": ("Publisher", "Produttore"),
    "col.installed": ("Installed", "Installato"),
    "col.safety": ("Safety", "Sicurezza"),
    "col.action": ("Action", "Azione"),
    "col.kind": ("Kind", "Tipo"),
    # recommendations
    "cat.temp": ("Temporary files", "File temporanei"),
    "cat.browser": ("Browser caches", "Cache dei browser"),
    "cat.dev": ("Developer caches and tools", "Cache e strumenti di sviluppo"),
    "cat.apps": ("Application data", "Dati delle applicazioni"),
    "cat.projects": ("Idle projects", "Progetti fermi"),
    "cat.system": ("Windows system", "Sistema Windows"),
    "cat.archive": ("Move to another drive", "Da spostare su un altro disco"),
    "cat.files": ("Your files", "I tuoi file"),
    "cat.windows": ("The Windows on this drive", "Il Windows su questo disco"),
    "safety.safe": ("Safe", "Sicuro"),
    "safety.caution": ("Check first", "Verifica prima"),
    "safety.system": ("System", "Sistema"),
    "safety.archive": ("Archive", "Archivio"),
    "action.delete": ("Can be cleaned here", "Pulibile da qui"),
    "action.open": ("Review in Explorer", "Controlla in Esplora file"),
    "action.guide": ("Guided", "Guidata"),
    "rec.clean": ("Clean checked…", "Pulisci selezionati…"),
    "rec.all_safe": ("Clean everything safe…", "Pulisci tutto il sicuro…"),
    "rec.all_safe_tip": (
        "Ticks every item marked safe and shows what will be removed before doing anything.",
        "Seleziona tutte le voci sicure e mostra cosa verrà rimosso prima di fare qualsiasi "
        "cosa.",
    ),
    "rec.open": ("Open folder", "Apri cartella"),
    "rec.copy": ("Copy command", "Copia comando"),
    "rec.tool": ("Open Windows tool", "Apri strumento Windows"),
    "rec.command": ("Command (run in an administrator terminal):", "Comando (terminale amministratore):"),
    "rec.none_checked": ("Tick at least one item.", "Seleziona almeno una voce."),
    "rec.confirm_title": ("Confirm cleanup", "Conferma pulizia"),
    "rec.still_open": (
        "These programs are open:\n\n{apps}\n\nClose them first, or the files they are using "
        "will be skipped. Continue anyway?",
        "Questi programmi sono aperti:\n\n{apps}\n\nChiudili prima, altrimenti i file che "
        "stanno usando verranno saltati. Continuare comunque?",
    ),
    "rec.confirm": (
        "{n:,} items, about {size}, will be removed from:\n\n{titles}\n\n{how}\n\nContinue?",
        "{n:,} elementi, circa {size}, saranno rimossi da:\n\n{titles}\n\n{how}\n\nContinuare?",
    ),
    "rec.how_trash": (
        "They go to the Recycle Bin: space is freed when you empty it.",
        "Vanno nel Cestino: lo spazio si libera quando lo svuoti.",
    ),
    "rec.how_permanent": (
        "Temporary files are deleted permanently (not recoverable). "
        "Everything else goes to the Recycle Bin.",
        "I file temporanei sono eliminati definitivamente (non recuperabili). "
        "Il resto va nel Cestino.",
    ),
    "rec.result": (
        "Removed {n:,} items ({size}). Skipped {skipped:,} (in use or not permitted).\n"
        "Scan again to refresh the numbers.",
        "Rimossi {n:,} elementi ({size}). Saltati {skipped:,} (in uso o non permessi).\n"
        "Analizza di nuovo per aggiornare i numeri.",
    ),
    # files
    "file.open": ("Show in Explorer", "Mostra in Esplora file"),
    "file.trash": ("Move to Recycle Bin…", "Sposta nel Cestino…"),
    "file.trash_confirm": ("Move to the Recycle Bin?\n\n{path}", "Spostare nel Cestino?\n\n{path}"),
    # programs
    "prog.open": ("Open Windows “Installed apps”", "Apri “App installate” di Windows"),
    "prog.hint": (
        "Sizes are those declared by each installer and can be missing or low. "
        "Uninstall from Windows settings.",
        "Le dimensioni sono quelle dichiarate dagli installer e possono mancare o essere basse. "
        "Disinstalla dalle impostazioni di Windows.",
    ),
    # archive
    "arch.target": (
        "Suggested destination: drive {drive} ({free} free).",
        "Destinazione suggerita: disco {drive} ({free} liberi).",
    ),
    "arch.no_target": (
        "No other fixed drive found: use an external disk.",
        "Nessun altro disco fisso trovato: usa un disco esterno.",
    ),
    # vhdx
    "vhdx.title": ("Virtual disks (.vhdx)", "Dischi virtuali (.vhdx)"),
    "vhdx.hint": (
        "Virtual disks grow but never shrink on their own. Compacting returns the unused space.",
        "I dischi virtuali crescono ma non si riducono da soli. La compattazione recupera lo "
        "spazio inutilizzato.",
    ),
    "vhdx.compact": ("Compact selected…", "Compatta selezionato…"),
    "vhdx.other": (
        "Belongs to another product: not compacted by WinDiskCleaner.",
        "Appartiene a un altro prodotto: WinDiskCleaner non lo compatta.",
    ),
    "vhdx.docker_running": (
        "Docker Desktop is running. Quit it (tray icon → Quit) and try again.",
        "Docker Desktop è in esecuzione. Chiudilo (icona nella barra → Quit) e riprova.",
    ),
    "vhdx.confirm": (
        "Compact this virtual disk?\n\n{path}\n\nThis will:\n"
        "1. run “wsl --shutdown” (closes every running WSL distribution and container);\n"
        "2. ask for administrator rights (UAC prompt);\n"
        "3. run diskpart “compact vdisk” on the file.\n\n"
        "Data inside the disk is not deleted. It can take several minutes.",
        "Compattare questo disco virtuale?\n\n{path}\n\nVerrà eseguito:\n"
        "1. “wsl --shutdown” (chiude ogni distribuzione WSL e container attivo);\n"
        "2. richiesta di diritti di amministratore (finestra UAC);\n"
        "3. diskpart “compact vdisk” sul file.\n\n"
        "I dati nel disco non vengono eliminati. Può richiedere diversi minuti.",
    ),
    "vhdx.started": (
        "diskpart is running in its own window. Scan again when it closes.",
        "diskpart è in esecuzione nella sua finestra. Analizza di nuovo quando si chiude.",
    ),
    "kind.docker": ("Docker", "Docker"),
    "kind.wsl": ("WSL", "WSL"),
    "kind.other": ("Other", "Altro"),
    # duplicates
    "dup.find": ("Find duplicates", "Cerca duplicati"),
    "dup.hint": (
        "Compares files of 1 MB or more by content. Windows and program folders are excluded.",
        "Confronta per contenuto i file da 1 MB in su. Cartelle di Windows e dei programmi escluse.",
    ),
    "dup.progress": ("Comparing… group {i:,} of {n:,}", "Confronto… gruppo {i:,} di {n:,}"),
    "dup.summary": (
        "{groups:,} groups, {size} recoverable.",
        "{groups:,} gruppi, {size} recuperabili.",
    ),
    "dup.group": ("{n} copies × {size} — {wasted} recoverable", "{n} copie × {size} — {wasted} recuperabili"),
    "dup.trash": ("Move checked to Recycle Bin…", "Sposta selezionati nel Cestino…"),
    "dup.keep_one": (
        "Leave at least one copy unchecked in every group.",
        "Lascia almeno una copia non selezionata in ogni gruppo.",
    ),
    "dup.confirm": (
        "Move {n:,} files ({size}) to the Recycle Bin?",
        "Spostare {n:,} file ({size}) nel Cestino?",
    ),
}


# ---- added with settings, guided checks, the journal, commands and updates ------------
S.update({
    "ui.close": ("Close", "Chiudi"),
    "ui.settings": ("Settings", "Impostazioni"),
    "ui.admin": ("Administrator", "Amministratore"),
    "ui.run_admin": ("Restart as administrator", "Riavvia come amministratore"),
    "ui.run_admin_tip": (
        "Needed to read every folder, to run system commands and to delete protected "
        "leftovers. Windows will ask for confirmation, then the same drive is scanned again.",
        "Serve per leggere tutte le cartelle, eseguire i comandi di sistema ed eliminare "
        "residui protetti. Windows chiederà conferma, poi lo stesso disco viene rianalizzato.",
    ),
    "tab.log": ("Deleted files", "File eliminati"),
    "col.when": ("When", "Quando"),
    "col.how": ("How", "Come"),
    "col.state": ("State", "Stato"),
    "action.review": ("Guided check", "Controllo guidato"),
    "file.protected": ("Protected: WinDiskCleaner never deletes this", "Protetta: WinDiskCleaner non la elimina mai"),
    "file.exclude": ("Never touch this (add to exclusions)", "Non toccare mai (aggiungi alle esclusioni)"),
    "file.trash_confirm": (
        "Move to the Recycle Bin?\n\n{path}\n{size}",
        "Spostare nel Cestino?\n\n{path}\n{size}",
    ),
    "rec.review": ("Guided check…", "Controllo guidato…"),
    "rec.result_bin": (
        "{size} are now in the Recycle Bin: the space is freed when you empty it. Until then "
        "you can restore them from the “Deleted files” tab.",
        "{size} sono ora nel Cestino: lo spazio si libera quando lo svuoti. Fino ad allora "
        "puoi ripristinarli dalla scheda “File eliminati”.",
    ),
    # commands and terminal
    "cmd.need_admin": (
        "This command needs administrator rights.\n\nRestart WinDiskCleaner as administrator now? "
        "It scans the same drive again by itself.",
        "Questo comando richiede i diritti di amministratore.\n\nRiavviare WinDiskCleaner come "
        "amministratore adesso? Rianalizza da solo lo stesso disco.",
    ),
    "rev.need_admin": (
        "Removing these items needs administrator rights.\n\nRestart WinDiskCleaner as "
        "administrator now? It scans the same drive again by itself. With No you can go on, but "
        "what needs those rights will be skipped.",
        "Per rimuovere queste voci servono i diritti di amministratore.\n\nRiavviare "
        "WinDiskCleaner come amministratore adesso? Rianalizza da solo lo stesso disco. Con No "
        "puoi continuare, ma ciò che richiede quei diritti verrà saltato.",
    ),
    "cmd.bad_value": (
        "Use only letters, digits and . _ : / - (no spaces).",
        "Usa solo lettere, cifre e . _ : / - (senza spazi).",
    ),
    "cmd.confirm": (
        "This changes your system. Run it?\n\n{line}",
        "Questo comando modifica il sistema. Eseguirlo?\n\n{line}",
    ),
    "term.running": ("Running…", "In esecuzione…"),
    "term.stop": ("Stop", "Interrompi"),
    "term.exit": ("Finished with exit code {code}.", "Terminato con codice di uscita {code}."),
    "term.not_found": (
        "Command not found: the program is not installed or not on PATH.",
        "Comando non trovato: il programma non è installato o non è nel PATH.",
    ),
    # guided check
    "rev.delete": ("Delete (Recycle Bin)", "Elimina (Cestino)"),
    "rev.move": ("Move to {drive}", "Sposta su {drive}"),
    "rev.moving": ("Move", "Sposta"),
    "rev.keep": ("Keep", "Tieni"),
    "rev.back": ("Back", "Indietro"),
    "rev.keep_rest": ("Keep all the rest", "Tieni tutti i restanti"),
    "rev.execute": ("Do it", "Esegui"),
    "rev.change_dest": ("Change destination…", "Cambia destinazione…"),
    "rev.counter": ("Item {i} of {n}", "Elemento {i} di {n}"),
    "rev.detail": (
        "{size} — last modified {modified}\n{path}",
        "{size} — ultima modifica {modified}\n{path}",
    ),
    "rev.sum_delete": (
        "To the Recycle Bin: {n} items, {size}.",
        "Nel Cestino: {n} elementi, {size}.",
    ),
    "rev.sum_move": (
        "To move: {n} items, {size}, into {dest} (copied, verified, then removed here).",
        "Da spostare: {n} elementi, {size}, in {dest} (copiati, verificati, poi rimossi da qui).",
    ),
    "rev.sum_keep": ("Kept: {n} items.", "Tenuti: {n} elementi."),
    "rev.empty": ("Nothing left to check here.", "Non c'è più nulla da controllare qui."),
    # programs
    "prog.uninstall": ("Uninstall…", "Disinstalla…"),
    "prog.leftovers": ("Find leftovers…", "Cerca residui…"),
    "prog.leftovers_tip": (
        "After uninstalling, looks in AppData, LocalLow and ProgramData for folders the "
        "program left behind.",
        "Dopo la disinstallazione cerca in AppData, LocalLow e ProgramData le cartelle "
        "lasciate dal programma.",
    ),
    "prog.after": (
        "When the uninstaller of “{name}” has finished, press “Find leftovers” to look for "
        "folders it left behind.",
        "Quando la disinstallazione di “{name}” è finita, premi “Cerca residui” per trovare "
        "le cartelle rimaste.",
    ),
    "prog.still_installed": (
        "“{name}” is still installed: its folders are in use. Uninstall it first.",
        "“{name}” è ancora installato: le sue cartelle sono in uso. Disinstallalo prima.",
    ),
    "prog.no_leftovers": ("No leftovers of “{name}” were found.",
                          "Non sono stati trovati residui di “{name}”."),
    "prog.confirm": (
        "Start the uninstaller of “{name}”?\n\nIts own window will guide you.",
        "Avviare il programma di disinstallazione di “{name}”?\n\nLa sua finestra ti guiderà.",
    ),
    "prog.confirm_settings": (
        "“{name}” has no uninstaller of its own. Open Windows “Installed apps” to remove it?",
        "“{name}” non ha un proprio disinstallatore. Aprire “App installate” di Windows per "
        "rimuoverlo?",
    ),
    "prog.hint": (
        "Sizes are those declared by each installer and can be missing or low. "
        "Select a program and press Uninstall.",
        "Le dimensioni sono quelle dichiarate dagli installer e possono mancare o essere basse. "
        "Seleziona un programma e premi Disinstalla.",
    ),
    # journal and Recycle Bin
    "log.hint": (
        "Everything WinDiskCleaner removed or moved. Items in the Recycle Bin and moved items can "
        "be put back where they were; temporary files, and what did not fit in the bin, were "
        "deleted for good.",
        "Tutto ciò che WinDiskCleaner ha rimosso o spostato. Gli elementi nel Cestino e quelli "
        "spostati si possono rimettere dov'erano; i file temporanei, e ciò che non entrava nel "
        "Cestino, sono eliminati per sempre.",
    ),
    "log.restore": ("Restore selected", "Ripristina selezionato"),
    "log.undo_last": ("Undo last cleanup", "Annulla ultima pulizia"),
    "log.undo_confirm": (
        "Put back everything the last cleanup sent to the Recycle Bin or moved to another "
        "drive? Items deleted for good cannot come back.",
        "Rimettere a posto tutto ciò che l'ultima pulizia ha mandato nel Cestino o spostato "
        "su un altro disco? Gli elementi eliminati definitivamente non possono tornare.",
    ),
    "log.undo_done": ("{n:,} items restored.", "{n:,} elementi ripristinati."),
    "log.undo_failed": ("{n:,} could not be restored (details below).",
                        "{n:,} non sono stati ripristinati (dettagli sotto)."),
    "log.restore_failed": ("Could not restore: {err}", "Impossibile ripristinare: {err}"),
    "log.restored": ("Restored:\n{path}", "Ripristinato:\n{path}"),
    "log.mode.trash": ("Recycle Bin", "Cestino"),
    "log.mode.permanent": ("Deleted for good", "Eliminato definitivamente"),
    "log.mode.moved": ("Moved to another drive", "Spostato su altro disco"),
    "log.state.removed": ("Removed", "Rimosso"),
    "log.state.compressed": ("Compressed", "Compresso"),
    "log.state.purged": ("Deleted from the bin", "Eliminato dal Cestino"),
    "bin.purge": ("Free {size} now", "Libera {size} adesso"),
    "bin.purge_confirm": (
        "Permanently delete from the Recycle Bin the {size} this cleanup just put there? The "
        "rest of the bin is not touched. These items can no longer be restored.",
        "Eliminare definitivamente dal Cestino i {size} appena messi da questa pulizia? Il "
        "resto del Cestino non viene toccato. Questi elementi non si potranno più ripristinare.",
    ),
    "bin.purged": ("{size} freed.", "{size} liberati."),
    "ui.busy": ("Another operation is running: wait for it to finish.",
                "È in corso un'altra operazione: attendi che finisca."),
    "ui.closing": ("Stopping the current operation, then closing…",
                   "Interrompo l'operazione in corso, poi chiudo…"),
    "log.state.restored": ("Restored", "Ripristinato"),
    "bin.open": ("Open Recycle Bin", "Apri Cestino"),
    "bin.empty": ("Empty Recycle Bin…", "Svuota Cestino…"),
    "bin.empty_now": ("Empty Recycle Bin now ({size})", "Svuota Cestino ora ({size})"),
    "bin.empty_confirm": (
        "Permanently delete everything in the Recycle Bin ({size})?\n\n"
        "This cannot be undone, and includes files you deleted outside WinDiskCleaner.",
        "Eliminare definitivamente tutto il contenuto del Cestino ({size})?\n\n"
        "Non si può annullare, e include i file eliminati fuori da WinDiskCleaner.",
    ),
    "rec.open_dups": ("Open the Duplicates tab", "Apri la scheda Duplicati"),
    "dup.pick": ("Tick the {n:,} copies in {folder}", "Seleziona le {n:,} copie in {folder}"),
    "dup.ticked": ("{n:,} copies ticked, {size}.", "{n:,} copie selezionate, {size}."),
    "bin.too_big_title": ("No room in the Recycle Bin", "Il Cestino non basta"),
    "bin.too_big": (
        "{n} items ({size}) do not fit in the Recycle Bin and are still where they were:\n\n"
        "{items}\n\nDelete them PERMANENTLY? They cannot be recovered afterwards. With No they "
        "stay in place.",
        "{n} elementi ({size}) non entrano nel Cestino e sono ancora al loro posto:\n\n"
        "{items}\n\nEliminarli DEFINITIVAMENTE? Dopo non si potranno recuperare. Con No restano "
        "dove sono.",
    ),
    "bin.left": ("no room in the Recycle Bin: left in place",
                 "non entra nel Cestino: lasciato dov'era"),
    "bin.not_emptied": (
        "Windows did not empty the whole Recycle Bin: some items are still there. Open it to see "
        "which ones.",
        "Windows non ha svuotato del tutto il Cestino: alcuni elementi sono ancora lì. Aprilo per "
        "vedere quali.",
    ),
    # closing summary
    "close.total": (
        "In this session WinDiskCleaner removed {n:,} items: {size}.",
        "In questa sessione WinDiskCleaner ha rimosso {n:,} elementi: {size}.",
    ),
    "close.trashed": (
        "{size} were MOVED TO THE RECYCLE BIN. That space is not free yet: empty the bin to "
        "free it for good, or restore the files from it if anything misbehaves.",
        "{size} sono stati SPOSTATI NEL CESTINO. Quello spazio non è ancora libero: svuota il "
        "Cestino per liberarlo definitivamente, oppure ripristina i file da lì in caso di anomalie.",
    ),
    "close.permanent": (
        "{size} were deleted for good (temporary files and what did not fit in the Recycle Bin): "
        "already free.",
        "{size} sono stati eliminati definitivamente (file temporanei e ciò che non entrava nel "
        "Cestino): già liberi.",
    ),
    "close.moved": ("{size} were moved to another drive.", "{size} sono stati spostati su un altro disco."),
    # settings
    "set.general": ("General", "Generale"),
    "set.exclusions": ("Exclusions", "Esclusioni"),
    "set.exclude_hint": (
        "WinDiskCleaner never proposes, removes, moves or compresses these folders and files, "
        "nor anything inside them.",
        "WinDiskCleaner non propone, rimuove, sposta né comprime mai queste cartelle e questi file, "
        "né ciò che contengono.",
    ),
    "set.exclude_folder": ("Add folder…", "Aggiungi cartella…"),
    "set.exclude_file": ("Add file…", "Aggiungi file…"),
    "set.exclude_remove": ("Remove", "Rimuovi"),
    "set.winapp2_none": (
        "Community rules: none. You can import a winapp2.ini (the rules file used by "
        "BleachBit and CCleaner, downloaded by you): its folders become suggestions to "
        "check one by one in the Advice tab after the next scan.",
        "Regole della community: nessuna. Puoi importare un winapp2.ini (il file di regole "
        "usato da BleachBit e CCleaner, scaricato da te): le sue cartelle diventano "
        "suggerimenti da controllare uno per uno nella scheda Consigli dopo la prossima "
        "scansione.",
    ),
    "set.winapp2": ("Community rules: {n:,} usable entries imported (winapp2.ini).",
                    "Regole della community: {n:,} voci utilizzabili importate (winapp2.ini)."),
    "set.winapp2_empty": ("That file holds no usable winapp2 entries.",
                          "Quel file non contiene voci winapp2 utilizzabili."),
    "set.winapp2_import": ("Import winapp2.ini…", "Importa winapp2.ini…"),
    "set.winapp2_remove": ("Remove community rules", "Rimuovi regole della community"),
    "set.about": ("About", "Informazioni"),
    "set.theme": ("Theme", "Tema"),
    "set.theme.system": ("Same as Windows", "Come Windows"),
    "set.theme.light": ("Light", "Chiaro"),
    "set.theme.dark": ("Dark", "Scuro"),
    "set.language": ("Language", "Lingua"),
    "set.lang.auto": ("Same as Windows", "Come Windows"),
    "set.old_days": ("A file is “old” after (days)", "Un file è “vecchio” dopo (giorni)"),
    "set.dup_min": ("Smallest file compared for duplicates", "File più piccolo confrontato per i duplicati"),
    "set.check_updates": ("Check for updates at startup", "Cerca aggiornamenti all'avvio"),
    "set.privacy": (
        "The update check is WinDiskCleaner's only network access: an anonymous request to GitHub. "
        "Nothing about you or your files is sent.",
        "La ricerca aggiornamenti è l'unico accesso alla rete di WinDiskCleaner: una richiesta "
        "anonima a GitHub. Non viene inviato nulla su di te o sui tuoi file.",
    ),
    "about.credits": (
        "Free and open source, MIT License.<br>Source, issues and releases: "
        "<a href='{repo}'>{repo}</a><br><br>Built with Python, Qt for Python (PySide6, LGPL) "
        "and PyInstaller.<br>Thanks to everyone who contributes cleanup rules.",
        "Libero e open source, licenza MIT.<br>Sorgente, segnalazioni e versioni: "
        "<a href='{repo}'>{repo}</a><br><br>Realizzato con Python, Qt for Python (PySide6, LGPL) "
        "e PyInstaller.<br>Grazie a chi contribuisce con regole di pulizia.",
    ),
    "about.check": ("Check for updates", "Cerca aggiornamenti"),
    # updates
    "upd.checking": ("Checking…", "Controllo in corso…"),
    "upd.available": ("WinDiskCleaner {version} is available.", "È disponibile WinDiskCleaner {version}."),
    "upd.current": ("You have the latest version.", "Hai l'ultima versione."),
    "upd.none": ("No release has been published yet.", "Nessuna versione è stata ancora pubblicata."),
    "upd.failed": ("Update check failed: {err}", "Ricerca aggiornamenti non riuscita: {err}"),
    "upd.notes": ("What's new", "Novità"),
    "upd.install": ("Install and restart", "Installa e riavvia"),
    "upd.open_page": ("Open download page", "Apri pagina di download"),
    "upd.downloading": ("Downloading the update…", "Download dell'aggiornamento…"),
    "upd.confirm": (
        "Download WinDiskCleaner {version} from GitHub, check its SHA-256, replace this exe and "
        "restart?",
        "Scaricare WinDiskCleaner {version} da GitHub, verificarne lo SHA-256, sostituire questo exe "
        "e riavviare?",
    ),
    "dup.progress": ("Comparing… {pct}%", "Confronto… {pct}%"),
    "dup.hint": (
        "Compares files by content, in parallel. Windows, program and virtual machine folders are "
        "excluded. Right-click a copy to tick all those in one folder.",
        "Confronta i file per contenuto, in parallelo. Cartelle di Windows, dei programmi e delle "
        "macchine virtuali escluse. Tasto destro su una copia per selezionare tutte quelle in una "
        "cartella.",
    ),
})
S.update({
    "ui.removing": ("Removing {i:,} of {n:,} — {path}", "Rimozione {i:,} di {n:,} — {path}"),
    "rec.tool": ("Open program / Windows tool", "Apri programma / strumento Windows"),
    "cmd.restore_point": (
        "Create a restore point first (system files and registry; not your own files)",
        "Crea prima un punto di ripristino (file di sistema e registro; non i tuoi file)",
    ),
    "term.aborted": (
        "Stopped here: this step failed, so the following ones were not run.",
        "Interrotto qui: questo passaggio è fallito, quindi i successivi non sono stati eseguiti.",
    ),
    "about.open_data": ("Open the settings and log folder", "Apri la cartella di impostazioni e log"),
})
for _unused in ("action.open", "rec.copy", "rec.command"):
    S.pop(_unused, None)
