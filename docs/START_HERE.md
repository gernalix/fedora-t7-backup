# Fedora T7 Backup: indice per attività

Un collegamento può avviare subito il job. La directory di mount da sola non
prova che sia collegato il T7; non aggirare i controlli d’identità. Un backup
riuscito, uno snapshot leggibile e un ripristino verificato sono prove diverse.

| Devo… | Leggo la sezione completa |
|---|---|
| Capire se il job è finito o se posso scollegare il disco | [Trigger, stato e backup manuale](human/OPERATIONS.md#collegamento-automatico-stato-e-backup-manuale) e [troubleshooting](human/troubleshooting.md) |
| Verificare un disco assente, sbagliato o un mount sospetto | [Identità e architettura](human/OPERATIONS.md#identità-e-architettura) e [registro incidenti](human/INCIDENT_REGISTRY.md) |
| Leggere snapshot o statistiche nel repository autorizzato | [Snapshot e statistiche](human/OPERATIONS.md#elencare-snapshot-e-statistiche) e [preparazione credenziale](human/OPERATIONS.md#custodia-1password-e-recupero-offline) |
| Verificare T7 senza sudo da Codex Desktop oppure revocare l’accesso | [Verifiche locali in sola lettura](human/OPERATIONS.md#verifiche-locali-in-sola-lettura), [identità](human/OPERATIONS.md#identità-e-architettura) e [credenziale](human/OPERATIONS.md#custodia-1password-e-recupero-offline) |
| Recuperare un file, la home o il ThinkPad | [Ripristino di un file o della home](human/OPERATIONS.md#ripristinare-un-file-o-la-home) e [disaster recovery](human/OPERATIONS.md#disaster-recovery-fedora) |
| Ricostruire Fedora o aggiornare una copia Clonezilla su un NVMe sostitutivo | [Kit di recupero](human/RECOVERY.md), [credenziale esterna](human/OPERATIONS.md#custodia-1password-e-recupero-offline) e [copertura](human/OPERATIONS.md#inclusioni-esclusioni-e-database) |
| Trovare cosa è incluso o escluso dallo snapshot | [Inclusioni, esclusioni e database](human/OPERATIONS.md#inclusioni-esclusioni-e-database) |
| Usare T7 come seconda copia di un export grande | [Seconda copia nella home](human/OPERATIONS.md#seconda-copia-di-un-export-grande-nella-home) |
| Testare il codice senza disco o notifiche | [Capsula fixture](../project-capsule.yaml) e [procedura agenti](human/OPERATIONS.md#procedura-per-agenti) |

L’archivio Restic non sostituisce un clone del disco. Il ripristino si prova
prima in una destinazione privata separata. Le ricevute storiche non
autorizzano a ripetere manutenzione, scritture o prove con il disco collegato.
