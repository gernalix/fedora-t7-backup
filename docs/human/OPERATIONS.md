# Operazioni Fedora T7 Backup — attività 684219

## Identità e architettura

Il dispositivo si chiama semplicemente **T7** nel contesto operativo. Fedora lo verifica come
`Samsung PSSD T7 Shield`, seriale `S6YGNS0Y903440H`, UUID
`4c75ac03-4c73-43f8-afd9-f90db49a74fc`, ext4 label `T7_BACKUP`, montato in
`/mnt/T7_BACKUP`. Un supporto recovery storico distinto non è il T7 e non deve
mai essere usato come destinazione.

Il repository `/mnt/T7_BACKUP/restic-fedora` è cifrato da Restic. La password è
custodita in 1Password e materializzata nel file effimero
`/run/bitwarden-fedora-t7/restic_password`
(`root:root 0600`) e consegnata da systemd al servizio tramite una
credenziale privata in RAM. Il job rifiuta
mount assente, UUID/label/seriale/modello errati o mount ricaduto sul disco
interno.

## Collegamento automatico, stato e backup manuale

Tenere normalmente il T7 scollegato. Il collegamento USB del seriale corretto
attiva udev, che delega a `t7-restic-backup.service`. Il servizio attende la
partizione, monta, verifica identità/repository/spazio, esegue backup+retention,
le manutenzioni dovute, `sync`, smonta e invia Telegram. Scollegare solo dopo la
notifica di successo. Se fallisce, leggere la notifica: `Può essere scollegato:
no` significa che il mount non è stato chiuso.

Per leggere esito e stato, senza avviare il backup:

```bash
systemctl status t7-restic-backup.service t7-restic-reminder.timer
sudo journalctl -u t7-restic-backup.service -n 200
findmnt /mnt/T7_BACKUP
lsblk -o NAME,TYPE,FSTYPE,UUID,MOUNTPOINTS
```

Per seguire il backup senza avviarlo, esegui `scripts/t7-dashboard` dal
repository. Con `--once` ottieni una sola lettura. Per richiamarlo da qualsiasi
terminale puoi installare il solo comando nel tuo profilo con
`install -Dm755 scripts/t7-dashboard ~/.local/bin/t7-dashboard`.
Ctrl+C chiude la vista e lascia il servizio in esecuzione.

La percentuale riguarda la copia. Con accesso al file di stato di Restic
mostra i byte elaborati sul totale rilevato, che può variare durante la scansione.
L'opzione facoltativa `--sudo` usa `sudo -n` solo per leggere la coda del file
protetto con `tail`, se già autorizzato. In assenza dei dati, `≈` indica il
tempo trascorso rispetto alla mediana delle ultime tre copie disponibili.
Superata la mediana, la vista sospende la stima. La riga `Fine copia`
usa la previsione di Restic quando comunica
i secondi residui, altrimenti la velocità media dei byte elaborati dall'inizio
della copia oppure lo storico quando mancano i contatori. La previsione può
cambiare mentre Restic trova altri file o riusa dati già salvati.

Se parte il controllo completo, la barra riparte per la sola lettura dei dati.
La riga `Fine verifica` stima il tempo sui byte letti dal servizio rispetto allo
spazio occupato sul T7, alla velocità media osservata. Attendi almeno dieci
secondi per il primo campione. Dopo tre minuti è disponibile anche una stima
istantanea con `--once` basata sulla media dall'inizio della lettura.
Cache, letture precedenti e altri dati sul disco possono alterare la previsione.
Il controllo a campione del 5% non usa questa stima. Le ore indicate escludono
le fasi successive di manutenzione, sincronizzazione e smontaggio.

I GB scritti sul T7 provengono dai contatori del servizio e includono l'attività sul disco
dopo compressione e deduplicazione. Anche a copia finita attendi la conferma
di smontaggio e la notifica di successo.

Solo per un backup manuale esplicitamente autorizzato:
`sudo systemctl start t7-restic-backup.service`. Il job può anche applicare
retention e manutenzione; non usarlo per leggere uno stato.

Ogni collegamento crea un backup. Dopo la copia, `forget` applica una sola
volta la conservazione di 7 giornalieri, 5 settimanali, 12 mensili e 3 annuali
per host e percorsi. Il file di stato con permessi `0600` limita il controllo
del 5% e la pulizia a una volta ogni 7 giorni, la lettura completa a una volta
ogni 30 giorni. Il promemoria a 30 minuti dal successo viene inviato solo se
il seriale è ancora sul bus.

Quando la pulizia è dovuta, il servizio esegue `restic prune` con i parametri
standard anche se non sono scadute altre copie in quel momento. Confronta gli
identificativi degli snapshot prima e dopo e, se cambiano gli indici, esegue
un controllo strutturale senza ripetere la lettura dei dati. Un errore
interrompe il job prima dell'aggiornamento dello stato delle manutenzioni.
Nel registro cerca `retention_prune_success=yes`, `snapshots_unchanged=yes`
e `index_check=verified` oppure `index_check=unchanged`. Il valore
`space_delta_bytes` è la differenza tra i byte disponibili sul filesystem
dopo e prima della pulizia, misurati dopo la sincronizzazione. Un valore
positivo indica spazio recuperato. Zero è possibile anche dopo una pulizia
correttamente eseguita.

Durante il backup systemd limita a 120 MB/s le letture del servizio sul disco
fisico che contiene `/home`. Il limite riduce la contesa con le applicazioni
locali e può allungare il backup. Le scritture sul T7, la selezione dei file e
la retention seguono le impostazioni esistenti. Sul job attivo, verifica il
limite in `io.max` sotto il `ControlGroup` del servizio e confronta la pressione
I/O di Fedora durante il backup.

Disabilitare temporaneamente il trigger: rinominare con prudenza la regola
`/etc/udev/rules.d/90-t7-name.rules`, poi `sudo udevadm control --reload-rules`;
ripristinarla e ricaricare per riattivare. Non modificare UUID/seriale.

## Verifiche locali in sola lettura

Per il monitoraggio da Codex Desktop o da un terminale senza privilegi si può
abilitare un accesso facoltativo per l’account locale `daniele`. Dal checkout
verificato, dopo l’installazione del backup e con il servizio fermo, l’utente
installa la dashboard e un amministratore abilita i due socket locali una volta.

```bash
install -Dm755 scripts/t7-dashboard ~/.local/bin/t7-dashboard
sudo /usr/bin/python3 -ISB scripts/t7-inspection-setup install
```

L’installazione verifica proprietari e gruppo privato, rifiuta destinazioni
preesistenti e attiva solo i canali locali. Non avvia il backup, non cambia
`sudoers`, polkit, udev o i timer. I socket sono attivi anche dopo il riavvio.
Ogni processo dell’account può chiedere le stesse letture, incluse altre app.
L’accesso non distingue le chat e non è una concessione generale di privilegi.
Non eseguire la dashboard con `sudo`. La semplice apertura della dashboard non
richiede il montaggio. Quando il servizio sta copiando usa i contatori recenti
di Restic, se disponibili, e altrimenti mantiene la stima storica.

| Comando senza privilegi | Effetto |
| --- | --- |
| `t7-dashboard --once` | Stato e stima di avanzamento leggibili nel terminale. |
| `t7-dashboard --stato` | JSON con fase, contatori disponibili, ultimo snapshot registrato e tempi delle manutenzioni. Non monta il disco e non apre il vault. |
| `t7-dashboard --copie` | JSON con numero, prima data, ultime 50 date e spazio libero del repository attuale. |
| `t7-dashboard --storico` | Stesso elenco per il solo archivio separato `restic-fedora-corrupt-20261103`. |
| `t7-dashboard --struttura` | `restic check` dei metadati attuali su richiesta, senza lettura completa dei pacchetti. |

Per le tre richieste sul supporto, eseguire prima `dim resolve T7 --json` e
riconciliare l’identità con quella persistente del backup. Usare il disco
già collegato, dopo il normale smontaggio. Collegarlo può avviare un nuovo
backup. Un controllo non ripete di sua iniziativa quelli periodici. Tenere il
T7 collegato fino al termine della richiesta. Non fidarsi della sola assenza di
un mount nella sessione desktop, perché il controllo ha un namespace privato.
La risposta positiva riporta `read_only=true` e `unmounted=true`. La verifica
strutturale deve avere anche `structure_ok=true`. Non prova il ripristino di
ogni file. Un errore oppure un’interruzione della connessione richiede la
verifica di unità, operazioni sul dispositivo e smontaggio prima dello scollegamento.

I file in `systemd/inspect` sono separati dall’installazione ordinaria. systemd
avvia il programma protetto da root soltanto su connessione a socket Unix
`root:daniele 0660`. L’identità del chiamante proviene dal kernel.
L’operazione è determinata dal socket e il programma non legge comandi o
percorsi dal chiamante. Il servizio di avanzamento non ha capacità aggiuntive
né credenziali. Il servizio di ispezione usa il preparatore 1Password Fedora
già configurato per `FEDORA_T7_BACKUP_PASSWORD` e `LoadCredential` a ogni
avvio. Non restituisce password, elenco dei file, errori grezzi o contenuti.

Il controllo acquisisce entrambi i lock locali nell’ordine del backup, richiede
il servizio inattivo, verifica modello, seriale, bus, partizione, UUID, etichetta
e sequenza del dispositivo. Monta ext4 con `ro,noload,nodev,nosuid,noexec` in
un namespace privato. Solo la cartella dei lock è sostituita temporaneamente
nella vista privata da una copia locale che include i lock esistenti. Restic
gira senza capacità, con cache privata. L’accesso non prevede sblocco, pulizia,
ripristino o riparazione. Se il disco è assente, occupato o non riconosciuto,
risolvere la causa senza forzare la lettura. In caso di `locked` verificare
il proprietario e l’età del lock. Per una diagnosi senza contenuti privati usare

```bash
systemctl show t7-restic-progress.socket t7-restic-inspect.socket -p ActiveState -p NConnections
systemctl list-units 't7-restic-inspect@*.service' --all --no-pager
```

Per revocare solo questo accesso, attendere che le verifiche siano terminate,
poi eseguire dal checkout della versione installata

```bash
sudo /usr/bin/python3 -ISB scripts/t7-inspection-setup remove
```

La revoca preserva il backup e il T7. Per aggiornare il programma di ispezione
rimuovere prima la versione installata e installare la nuova dopo la verifica.

## Elencare snapshot e statistiche

Avviare un comando transiente che riceve la credenziale senza mostrarla:

```bash
sudo systemd-run --wait --pipe --collect --unit=t7-restic-snapshots \
  -p LoadCredential=restic-password:/run/bitwarden-fedora-t7/restic_password \
  /usr/local/libexec/t7-restic-backup snapshots
sudo systemd-run --wait --pipe --collect --unit=t7-restic-stats \
  -p LoadCredential=restic-password:/run/bitwarden-fedora-t7/restic_password \
  /usr/local/libexec/t7-restic-backup stats
```

## Ripristinare un file o la home

Seguire la procedura [Disaster recovery Fedora](#disaster-recovery-fedora) per
aprire il T7 con i lock in funzione. Usare un target privato nuovo e
`restic restore --verify --include` con il percorso desiderato. Per la home
intera controllare prima dimensione e inode. Validare la copia prima di
trasferirla, conservando ownership, permessi e contesti. Per un recupero su
sistema funzionante effettuare il passaggio definitivo a scrittori fermi,
dopo l'esercitazione.

## Disaster recovery Fedora

Per il recupero dell'intero ambiente usare il [kit guidato](RECOVERY.md).
La procedura seguente resta disponibile per un recupero puntuale o manuale.
Il kit usa un mount privato temporaneo e i normali lock Restic.

1. Da un secondo computer recuperare questo runbook e la credenziale Restic
   tramite un accesso autorizzato a `FEDORA_T7_BACKUP_PASSWORD` in 1Password.
   Recuperare il campo `PASSWORD_BASE64` con il lettore autorizzato descritto nel
   [runtime 1Password](https://github.com/gernalix/1password-workflows/blob/main/docs/READER.md)
   e decodificarlo in un file root `0600` su tmpfs senza esporre il valore.
   In assenza di Internet,
   serve una copia protetta della stessa credenziale già verificata fuori dal
   ThinkPad. La copia cifrata locale di emergenza richiede anche il suo materiale host.
2. Avviare Fedora da supporto di recupero o su un nuovo disco. Installare
   Restic, SQLite e gli strumenti ext4. Rimandare l'installazione delle regole
   udev e del job T7 fino alla fine del recupero. Non formattare il T7.
3. Identificare il dispositivo con `dim resolve T7 --json` se disponibile.
   Verificare sempre sul kernel corrente modello Samsung PSSD T7 Shield, bus
   USB, seriale corrispondente alla copia del runbook/alla [regola udev](../../udev/90-t7-name.rules),
   partizione ext4, etichetta e UUID. Usare il percorso persistente
   `/dev/disk/by-id/` della partizione; un nome temporaneo di un inventario può
   essere obsoleto dopo una riconnessione USB. Fermarsi davanti a un'identità
   ambigua o a un filesystem che richiede interventi. Sul ThinkPad funzionante
   acquisire i lock locali `/run/t7-restic-connect.lock` e
   `/run/lock/t7-restic-backup.lock`, in quest'ordine, prima di montare il disco
   o aprire Restic. In una shell root usare
   `exec 8</run/t7-restic-connect.lock 9</run/lock/t7-restic-backup.lock`,
   quindi `flock -n -E 75 8 && flock -n -E 75 9`. Proseguire solo con exit 0 e
   tenere aperti i descrittori fino a smontaggio avvenuto.
4. Su un host di recupero isolato montare la partizione verificata in
   `/mnt/T7_BACKUP` con `nosuid,nodev,noexec`. Il repository originale deve
   poter creare i normali lock Restic. Se il supporto può essere aperto soltanto
   in sola lettura, preparare una copia cifrata del repository su un altro
   filesystem privato con spazio sufficiente e verificare la copia con i suoi
   lock. Controllare spazio e inode anche sulla destinazione del restore.
5. Come root eseguire i comandi seguenti. Usare una directory su disco
   cifrato, scegliendo uno snapshot preciso dopo averne controllato data e
   contenuto. I comandi chiamano Restic direttamente e rispettano i suoi lock.
   Per una cancellazione selezionare il percorso esatto; per una corruzione
   confrontare più date precedenti alla prima evidenza del problema.

```bash
umask 077
export RESTIC_REPOSITORY=/mnt/T7_BACKUP/restic-fedora
export RESTIC_PASSWORD_FILE=/run/bitwarden-fedora-t7/restic_password
restic snapshots
# Impostare SNAP all'ID scelto prima di proseguire.
test -n "${SNAP:?Impostare SNAP}"
staging=$(mktemp -d /var/tmp/t7-recovery.XXXXXXXX)
restic ls "$SNAP" /var/lib/t7-restic-backup/manifest --recursive
restic restore "$SNAP" --target "$staging" --verify \
  --include /var/lib/t7-restic-backup/manifest
sqlite3 -readonly \
  "$staging/var/lib/t7-restic-backup/manifest/databases/fedora-system-monitor.sqlite3" \
  'PRAGMA integrity_check; PRAGMA foreign_key_check; SELECT COUNT(*) FROM periodic_metrics;'
```

6. Per un file o una directory usare un nuovo staging e `--include` con il
   percorso scelto. Prima di un ripristino esteso, dimensionare la destinazione
   con `restic stats "$SNAP" --mode restore-size` e controllare il numero di file.
   Per un controllo dei metadati usare `restic check`; aggiungere
   `--read-data-subset=2G` per un campione di pack o `--read-data` per leggere
   tutti i pack, dopo aver pianificato l'I/O. Un esito del campione copre la
   quantità dichiarata dal comando. Se un lock è occupato, interrompere la
   prova e verificare l'operazione proprietaria.
7. Dal manifest recuperare elenchi RPM e Flatpak, mount, SELinux, systemd e
   layout disco. Reinstallare il sistema, i pacchetti e il bootloader sul
   disco sostitutivo. Recuperare home, dati applicativi e configurazioni in
   staging. Applicare selettivamente dati, permessi, UID/GID e contesti SELinux
   sul nuovo sistema. Verificare offline i database. Per i link assoluti
   controllare il target senza dereferenziare verso l'host in uso. Avviare i
   servizi uno alla volta sul nuovo host, dopo aver controllato dipendenze e credenziali.

Il T7 conserva file e configurazioni. Il partizionamento, la chiave del disco
interno, le sessioni legate all'hardware, le immagini dei container e i mount
esterni richiedono le rispettive procedure di recupero. In caso di perdita del
solo T7 preservare il disco interno e verificare eventuali altre copie prima
di configurare un nuovo supporto. Per il recupero dei dati su Oracle consultare
il runbook del servizio Oracle, perché ha destinazioni e credenziali distinte.

## Custodia 1Password e recupero offline

Il preparatore `/usr/local/sbin/op-t7-prepare` legge il solo campo
`PASSWORD_BASE64` di `FEDORA_T7_BACKUP_PASSWORD` tramite il lettore 1Password
di sistema. Verifica prima che la custodia di emergenza sia stata preparata
e riletta con la procedura del runtime comune. L'unità
`t7-restic-vault-prepare.service` termina prima di `LoadCredential`.
Il percorso effimero esistente resta stabile, directory root 0700 e file
root 0600. Il nome storico della cartella non richiede software Bitwarden.
Non avviare il backup per provare il collegamento.

Solo l'assenza di rete accertata consente di usare la copia cifrata di
emergenza sotto `/etc/onepassword-consumers`. Verificare la data indicata
nell'avviso. Errori di autorizzazione, profilo, quota, certificato o tempo
scaduto bloccano l'operazione. Conservare separatamente il materiale di
recupero originale. Il cambio di gestore non ruota la chiave Restic.

Prima dei comandi transitori mostrati sopra, preparare il file con
`sudo systemctl start t7-restic-vault-prepare.service`. Prima di accedere al
disco, risolvere e verificare l'identità con `dim resolve T7 --json`.
La copia legacy protetta resta materiale di recupero finché l'accettazione
sul ciclo ordinario e il recupero esterno non sono completati.

Le tre unit di backup, reminder e retry impostano
`T7_TELEGRAM_REFERENCE=FEDORA_TELEGRAM_ENV`. Il notifier risolve ogni invio
tramite `/usr/local/sbin/op-runtime-read`, richiedendo soltanto token e
destinazione noisy. Il runtime seleziona il token canonico condiviso nel vault.
Quando il riferimento è impostato, non viene usato il file Telegram legacy né
un token ereditato come ripiego. Un errore vault entra nella coda di retry già
esistente, senza invio e senza salvare i diagnostici grezzi del provider.
I comandi manuali del notifier devono impostare lo stesso riferimento.
Questa selezione non avvia job, invii di prova o nuovi timer.

## Conservare e cambiare password

Il file canonico non va stampato, passato come argomento, copiato nei repository
o rigenerato dall'installer. Prima di qualsiasi rotazione, conservarne una copia
esterna verificata, usare `restic key passwd` con file privati `0600`, testare
listing e restore read-only, quindi sostituire atomicamente il file canonico.
La rotazione richiede un'azione umana esplicita; non rimuovere la vecchia chiave
prima della prova di recuperabilità.

## Inclusioni, esclusioni e database

Inclusi: `/home`, `/root`, `/etc`, `/usr/local`, `/opt`, `/var/lib`,
`/var/spool`, `/var/www`, `/srv`, `/boot`. Esclusi: cache, Trash, SDK Android
scaricabile, repository Flatpak, coredump, layer immagine Podman, filesystem
virtuali, tmp, swap, T7 e repository stesso. Mount annidati non vengono seguiti.

Oltre a `config/excludes.txt`, la funzione `backup_files` in
`scripts/t7-restic-backup` elenca le sottocartelle rigenerabili di
`build/intermediates` per i moduli Android di PersonalHub e twig-personal.
Le regole sono circoscritte ai progetti in `~/projects`, ai loro worktree
attivi e alla sottocartella `original` dei worktree conservati da
codex-github-autosync. Riguardano compilazioni, risorse unite e librerie
elaborate. Restano inclusi i sorgenti, le configurazioni, le chiavi di firma
nelle loro sedi, gli output di rilascio, i simboli nativi, le mappe di
offuscamento e gli AAB in `intermediary_bundle`. Non tenere file unici in
directory di compilazione rigenerate da Gradle. Le regole valgono per le
nuove copie. I dati precedenti rimangono recuperabili finché li referenzia
almeno uno snapshot conservato.

Il database SQLite attivo di Fedora System Monitor viene copiato online e
verificato prima del backup. I file DB/WAL/SHM live sono esclusi. Per gli
altri archivi applicativi verificare le copie SQLite o i dump del progetto
proprietario. Il manifest enumera container e volumi Podman root e utente.
Confrontare i dati effettivamente presenti nello snapshot con la procedura
di reinstallazione di immagini, container e servizi.

## Seconda copia di un export grande nella home

Lo snapshot T7 include la home interna ma non seleziona `/mnt/Seagate6TB`.
Prima di acquisire un export a più parti, verifica spazio reale, destinazione
privata sul filesystem della home e assenza di esclusioni nella configurazione
installata. Per Google Foto usa il download via link email invece di scrivere
il pacchetto in Drive. Registra l'elenco della nuova esportazione e la scadenza,
verifica il CRC di ogni ZIP e conserva un manifest locale SHA-256. Non estrarre
tutto durante la preparazione: serve spazio anche per il normale uso di Fedora.

Se il T7 è sano e ha capacità, usa il backup ordinario, senza nuovi timer.
Verifica nella stessa istantanea tutte le parti e il manifest. Verifica
leggibilità e hash delle parti in una destinazione privata separata prima
di considerarla una seconda copia completa. Un singolo file ripristinato
prova il percorso, non l'intero export. Non eliminare l'originale cloud
in base a un job verde o una cartella montata.

## T7 scollegato, visibilità e rimozione

Con T7 scollegato il servizio fallisce visibilmente prima di scrivere. Il mount
`fstab` sotto `/mnt` può non comparire automaticamente in Nautilus; aprire
`/mnt/T7_BACKUP` con `Ctrl+L` o usare il bookmark T7.

Disattivazione conservativa:

```bash
sudo ./scripts/uninstall.sh
```

Lo script preserva repository, password canonica, configurazione, stato e cache.
La cancellazione di questi elementi è separata, manuale e distruttiva.

Per i risultati misurati consultare il [rapporto del 2 dicembre 2026](https://github.com/gernalix/oracle-backup-service/blob/main/reports/disaster-recovery-20261202.md).

## Procedura per agenti

1. **Prepara.** Apri `AGENTS.md` e `project-capsule.yaml` nella radice; verifica con `git status --short --branch` e `git rev-parse HEAD` quale sorgente stai leggendo.
2. **Esegui.** Risolvi l'identità T7 con `dim resolve T7 --json` e conferma mount e repository Restic come indicato sopra. Per un backup mancante verifica separatamente preparazione, risultato della copia e snapshot leggibile. Per un ripristino usa la destinazione isolata documentata e confronta manifest e checksum. Conserva ricevute separate per backup, ripristino e notifica.
3. **Valida.** Per una modifica esegui `mv-workflow plan --base origin/<ramo-canonico>` e `mv-workflow check --mapped --base origin/<ramo-canonico>` da quel worktree. Sostituisci `<ramo-canonico>` con il ramo indicato dal progetto. Se il piano segnala un percorso senza verifica, esegui il controllo pertinente definito nella capsula e registra il motivo della scelta. Per una regressione generale usa `mv-workflow check --select test_full`.
4. **Registra.** Registra SHA, comando, exit code e prova osservata. Usa `PASS_LOCAL` per i controlli riusciti su Fedora. Riporta a parte il riscontro operativo eventualmente richiesto e il punto esatto da cui riprendere in caso di blocco.

Riferimenti locali: [`docs/ai/PROJECT.md`](../ai/PROJECT.md).
