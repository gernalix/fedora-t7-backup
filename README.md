# Fedora T7 Backup

Encrypted, deduplicated Restic snapshots of configured Fedora files on the
verified external disk **T7**. Not a sector-level clone.

For a failed SSD, see [Recover Fedora](docs/human/RECOVERY.md). The portable
kit works from existing snapshots, including after a Clonezilla image has
been restored to a replacement NVMe. It never writes a partition table.

Start at [the task index](docs/START_HERE.md). The connection trigger starts a
real backup; do not attach the disk as a source test. No credential or backed-up
content belongs in Git. For stable identity, use the device checks in the
[operations guide](docs/human/OPERATIONS.md#identità-e-architettura), not a
guessed kernel device name.
