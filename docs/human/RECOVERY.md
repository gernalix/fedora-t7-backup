# Ripristinare Fedora sul ThinkPad

Se si rompe l’SSD, scegli il punto di partenza disponibile.

| Cosa hai | Come ripartire |
|---|---|
| Immagine Clonezilla verificata | Recupera l’intero disco su un NVMe sostitutivo. Se lo snapshot T7 è più recente, usa il kit per recuperare i dati successivi. |
| Solo il T7 e la sua credenziale | Installa una Fedora Workstation della stessa versione su un disco nuovo. Usa il kit per riprendere file, applicazioni e impostazioni. |
| Serve un solo file | Segui [il recupero puntuale](OPERATIONS.md#ripristinare-un-file-o-la-home). |

Il kit **non avvia un backup, non partiziona e non reinstalla Fedora**.
Funziona anche con gli snapshot precedenti alla sua introduzione che contengono
il manifest di sistema. Non copiare né pubblicare la cartella di recupero o i
rapporti privati.

## Prima di un guasto

1. Conserva su un supporto indipendente il kit, la sua impronta verificata e
   una Fedora Live x86_64. Assicurati di poter accedere da un secondo dispositivo
   a 1Password e al materiale di recupero previsto per LUKS e per Restic.
   Le due credenziali sono distinte. Tieni i segreti fuori dal kit.
2. Per ripristinare anche partizioni, avvio e applicazioni in una volta sola,
   prepara un’immagine su **un altro disco dedicato**. Da [Clonezilla Live
   ufficiale](https://www.clonezilla.org/downloads.php), con Fedora spenta
   e il T7 scollegato, scegli `device-image`, `local_dev` e `savedisk`.
   Identifica il disco interno e il supporto di salvataggio per modello,
   seriale e capacità. Includi il disco intero con EFI e boot. Per conservare
   il contenitore LUKS lascialo chiuso e riserva lo spazio per l’intero
   volume con un margine. Proteggi anche il resto dell’immagine. Conserva
   separatamente l’eventuale passphrase aggiuntiva. Genera i checksum
   dell’immagine se disponibili e lascia attivo il controllo finale.
   Rinnova l’immagine dopo cambi importanti.
3. Continua a usare il T7 per i dati più recenti. Scegli per il recupero una
   copia coerente con la data dell’immagine e precedente all’eventuale danno.
   Una prova di avvio su un disco di riserva è la verifica conclusiva.

Per ricostruire il kit da un checkout Git verificato, senza privilegi,
esegui `scripts/make-recovery-kit DIRECTORY_OUTPUT`. La directory deve esistere.
Il comando prende da `HEAD` solo gli script e le guide necessari, scarica e
verifica il programma Restic e la licenza, quindi produce un archivio e il
file `.sha256`. Per lavorare senza rete aggiungi come secondo argomento la
cartella contenente `restic_0.20.0_linux_amd64.bz2` e `LICENSE.restic` già
verificati. Le [istruzioni di firma](https://restic.readthedocs.io/en/stable/020_installation.html#official-binaries)
spiegano come controllare la provenienza. Il kit richiede le
[correzioni al ripristino di Restic 0.20.0](https://github.com/restic/restic/releases/tag/v0.20.0)
e lascia invariato il programma di backup del PC.

## 1. Preparare il nuovo disco con il T7 scollegato

**Con Clonezilla**, avvia il supporto Live in modalità UEFI. Tieni il disco
originale fisicamente separato. Per [ripristinare l’immagine](https://clonezilla.org/show-live-doc-content.php?topic=clonezilla-live%2Fdoc%2F02_Restore_disk_image)
scegli `restoredisk`, ricontrolla l’immagine e verifica la destinazione prima
di confermare. **Il disco selezionato viene sovrascritto.** Usa un ricambio di
capacità in byte almeno pari all’originale. Non saltare i controlli di dimensione.
Se l’immagine basta, passa alla verifica finale. Nessuna copia T7 viene
applicata automaticamente all’avvio.

**Con Fedora nuova**, conserva l’installazione appena creata, il suo avvio e la
sua configurazione hardware. Crea gli utenti con gli stessi nomi e identificativi
numerici (UID e GID) degli originali. Se ti servono i numeri, trovi l’elenco
in `piano.json` dopo il recupero su un volume separato.

Avvia Fedora Live con la nuova installazione spenta. Sblocca e monta la radice
del nuovo sistema e i filesystem separati, compresa `/home` quando presente.
Gli esempi usano `/mnt/sistema`. Controlla i mount reali con `findmnt`.
Non avviare i servizi della vecchia macchina e non installare il job T7.

## 2. Verificare il kit e recuperare lo snapshot

Nella cartella con un solo archivio verificato e la sua impronta, usa una
directory di estrazione nuova. Controlla l’impronta anche rispetto alla copia
affidabile conservata a parte.

```bash
sha256sum --strict -c Fedora-Recovery-*.tar.gz.sha256
sudo test ! -e /root/fedora-recovery && sudo tar --no-same-owner -xzf Fedora-Recovery-*.tar.gz -C /root
REC=/root/fedora-recovery/scripts/t7-recover
sudo "$REC" doctor
```

Fermati se una verifica fallisce. `doctor` controlla i programmi senza
accedere al T7 o al gestore credenziali. Servono Python 3.12 o successivo,
systemd con udev, util-linux, e2fsprogs, coreutils, findutils e rsync. Il
kit contiene Restic x86_64. Se manca rsync installalo nella sessione Live.

Prepara la [credenziale autorizzata](OPERATIONS.md#disaster-recovery-fedora).
Se il file manca e il produttore di sistema `op-t7-prepare` è configurato, il
kit lo richiama. Su una Live pulita serve l’accesso indipendente alla stessa
chiave tramite il lettore autorizzato o la copia protetta di emergenza.
Il file atteso è `/run/bitwarden-fedora-t7/restic_password` su tmpfs, root
`0600` in directory root `0700`. Non incollare segreti in comandi o chat.
Il kit non contiene chiavi e non le rigenera.

Collega il T7 esclusivamente all’ambiente di recupero senza il job automatico.
Lascialo smontato. Il kit consulta DIM se installato, prende i due lock
locali, controlla il servizio, il modello, il seriale, la partizione, l’UUID,
l’etichetta e lo stato ext4. Usa un mount privato con scrittura per i normali
lock Restic. Non forza sblocchi, riparazioni o pulizie.

```bash
sudo "$REC" list
read -r -p "ID dello snapshot scelto per data (UTC) " SNAP
sudo "$REC" size "$SNAP"
```

Scegli una directory **nuova** su un volume LUKS capiente e privato. Il kit
controlla dimensione, margine e inode. Puoi usare la radice del nuovo disco
(`/mnt/sistema/.recupero`) se ha abbastanza spazio, oppure un altro volume
cifrato. Dopo Clonezilla il disco può essere già quasi pieno. L’esempio
presuppone un volume di lavoro distinto già montato in `/mnt/lavoro`.

```bash
WORK=/mnt/lavoro/recupero
sudo "$REC" stage "$SNAP" "$WORK"
```

`stage` ripristina l’intero snapshot in `files/` con verifica Restic, smonta il
T7 e verifica il database del monitor tramite SQLite. Se la copia si interrompe,
controlla prima servizio, mount e lock. Ripeti lo stesso comando aggiungendo
`--resume` con la stessa directory e lo stesso ID. Non aggiungere file alla
copia parziale. Se Restic è già terminato con successo puoi rieseguire
`sudo "$REC" review "$WORK"` senza T7. In caso di errore SQLite restano
utilizzabili le selezioni indipendenti. Controlla lo smontaggio prima di
scollegare il T7 e tienilo scollegato durante i passaggi successivi.

## 3. Trasferire solo ciò che serve

Leggi `piano.json` in privato. Per una nuova installazione usa il primo
comando. Per una copia Clonezilla già ripristinata usa il secondo.

```bash
sudo "$REC" files "$WORK" /mnt/sistema --standard
sudo "$REC" files "$WORK" /mnt/sistema --standard --after-image
```

È un’anteprima. Consulta `trasferimento.json` e `configurazioni.json`.
Ripeti **solo il comando scelto**, con `--apply`, dopo aver verificato
utente, mount, directory e data della copia. `--after-image` richiede lo
stesso identificativo di sistema dell’immagine e un NVMe interno con seriale
e WWN entrambi diversi da quelli registrati nel manifest. Il kit verifica
anche il disco di ciascuna destinazione. Se manca una prova, resta disponibile
la copia privata. Non cambiare gli identificativi per superare un controllo.

| Selezione | Cosa trasferisce |
|---|---|
| `--standard` | Tutte le home riconosciute, dati locali e database del monitor se presente e valido. |
| `--home UTENTE` | Una home completa, comprese impostazioni GNOME, progetti, profili e dati delle app presenti nello snapshot. |
| `--local` | `/usr/local`, `/opt`, `/srv` e `/var/www` se presenti. |
| `--monitor` | Il database separato di Fedora System Monitor dopo controllo di integrità, chiavi esterne e tabella delle misure. |
| `--data APP` | Una directory applicativa selezionata sotto `/var/lib`. Verifica prima la consistenza con gli strumenti dell’applicazione. |
| `--unit NOME.service` | Il file dell’unità verificata sotto `/etc/systemd/system`, senza abilitarla o avviarla. Sono ammessi anche timer, socket e path. |

Puoi ripetere `--home`, `--data` e `--unit`. Per recuperare solo alcuni
componenti ometti `--standard`. Verifica i contenuti del vecchio sistema
prima di rendere eseguibili programmi e servizi. Le directory selezionate
vengono sostituite integralmente. Il kit conserva la versione precedente
accanto a ciascuna destinazione in `.t7-ID-NOME/originale`. Prima prepara
`nuovo` e confronta contenuti e metadati con rsync. I file speciali sono
esclusi. La sostituzione avviene per componente.

Su Btrfs, con `--after-image`, il kit prova a condividere i blocchi dei
file invariati con la versione presente sul ricambio, anche se `WORK` si
trova su un altro disco. Le due copie restano modificabili separatamente.
Il confronto usa il contenuto anche quando dimensioni e date coincidono.
Solo i percorsi presenti nello snapshot vengono trasferiti. Gli elementi
esclusi dal backup T7 restano nella versione precedente. Serve comunque
spazio per l’estrazione completa, i file diversi e quelli che il filesystem
non può condividere. Una copia locale sullo stesso SSD non protegge da un
guasto del disco.

Se un trasferimento resta incompleto, leggi `trasferimento.json`, mantieni
il sistema spento e conserva entrambe le versioni. Per tornare indietro
sposta in una posizione privata il componente nuovo e rimetti `originale`
al nome di prima sullo stesso filesystem. Non eliminare le copie finché
non hai verificato il nuovo avvio. Il kit richiede il ripristino delle
etichette SELinux tramite `.autorelabel`. Il primo avvio può richiedere tempo.

## 4. Riprendere i programmi e verificare

Prima dell’accesso grafico controlla `login_review` nel piano. La home
ripristinata può avviare applicazioni e servizi utente. Verifica a parte
configurazioni di rete, gruppi, chiavi, servizi e regole udev. Mantieni
quelli necessari per l’avvio della nuova macchina.

Avvia la nuova Fedora senza T7. Estrai e verifica di nuovo il kit sotto
`/root`, imposta `REC` come sopra e rimonta il volume di lavoro. Se hai usato
`/mnt/sistema/.recupero`, ora `WORK=/.recupero`. Verifica i repository DNF
e le origini Flatpak attendibili. Per una reinstallazione usa

```bash
sudo "$REC" software "$WORK"
sudo "$REC" software "$WORK" --apply
```

Dopo Clonezilla aggiungi `--after-image` a entrambi. Consulta `software.json`
prima di applicare. Per includere anche le dipendenze mancanti aggiungi
`--all-rpm` già all’anteprima. Il kit usa i nomi e le architetture dei pacchetti
richiesti, esclude kernel e componenti di avvio e installa le versioni disponibili
dalle fonti già configurate. I Flatpak di sistema e utente restano separati.
Il comando rilegge gli inventari e segnala le mancanze anche se l’installatore
è uscito con successo. Puoi ripeterlo dopo aver risolto le dipendenze mancanti.

Controlla `unit_review` e le differenze sotto `/etc`. Avvia un servizio alla
volta dopo averne verificato dipendenze, dati e credenziali. Verifica desktop,
progetti, monitor, profilo energetico, dischi esterni e backup. Ripristina la
regola T7 per ultima. Non collegare il T7 finché l’avvio del job non è voluto.
Le sessioni legate all’hardware, i dati esterni e le [esclusioni del
backup](OPERATIONS.md#inclusioni-esclusioni-e-database) richiedono le rispettive procedure.
