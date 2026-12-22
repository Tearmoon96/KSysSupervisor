# Changelog

All notable changes to KSysSupervisor. Versions follow
[semantic versioning](https://semver.org); each release is tagged `v<version>`
on GitHub and ships as an AppImage and as a Python archive with
`install.sh` / `uninstall.sh` - since the Markdown viewer, in three editions.

## Unreleased

Security, in the disk utility's root helper (updating the app offers to
update the helper; please do):

- Wiping free space, searching by content and opening an image as a drive
  looked files up by name, as root, in folders that can belong to a user.
  Another program running as that user could have used a link there to have
  root delete, change the owner of, or open files it should not. These now
  work through files already opened, and PhotoRec runs as you, not as root.
- Nothing is written when the list of mounted filesystems cannot be read;
  before, that counted as "nothing is mounted".

Fixed:

- Replacing an existing image kept nothing of the old one if the drive turned
  out to be in use. The old image now stays until copying really starts.
- Restoring a lost partition on a drive without a partition table is refused
  when the drive holds one filesystem, encrypted volume, LVM or RAID as a
  whole: the new table would have damaged it.
- A swap partition made smaller was no longer accepted as swap.
- Rescuing a failing drive did not work from the recovery stick.
- An interrupted partition move is only finished on the drive it was started
  on, told apart by its partition table's ID, and not while it is in use.
- One file that could not be saved no longer ends a whole recovery.
- A format could be reported as failed although it had worked, when the drive
  also carried an older signature; and a partition left over from before a
  new table could be taken for the new one.
- `install.sh --fan-control` under a private umask left helpers the app could
  not see. `uninstall.sh` said nothing had been installed after removing it
  through sudo; `--purge` now also removes the log and the health history.

## 1.1.0

- Disk Utility (Tools menu): every drive and volume with its filesystem,
  mount point and usage, and each drive's health from its SMART data - SSD
  life left, data written, power-on hours, reallocated sectors - with a Good,
  Caution or Bad verdict and the reasons for it. No password needed to look.
- Formatting, of a whole drive or one partition, as exFAT, FAT32, NTFS, ext4,
  Btrfs, XFS or F2FS, quick or full, with warnings for choices that tend to be
  regretted. Mount, unmount, eject and rename.
- Format can restore a drive that is split up, or was written as an installer
  image, to one volume of its full size.
- Format and New partition offer every cluster size an exFAT, FAT32 or NTFS
  volume can have, with the usual one recommended and the cost of the others
  explained; the size made is read back from the new filesystem. Mounted
  volumes of these filesystems show their current cluster size.
- Maintain: TRIM now and the weekly TRIM on or off; fragmentation measured
  before defragmenting is offered, with a strong warning on SSDs; a check for
  errors that changes nothing, then a repair that is checked again; wiping of
  free space; the drive's self-test; the kernel's messages about a drive put
  into plain words. Drive health and SSD life left also show in the main
  window, with a notification when a drive's verdict gets worse.
- Copy: clone a drive or partition, every block or used blocks only, verified
  by reading back, optionally skipping unreadable areas; save and write image
  files, including installer images; rescue a failing drive to an image; open
  an image as a read-only drive.
- Partitions: new table, create, delete, resize and move, with the previous
  table saved before every change. A move that is interrupted is finished
  from where it stopped. Search for lost partitions and put them back.
- Recover Files: deleted files with their names on NTFS, FAT32 and exFAT;
  after a format, an NTFS drive's files in their folders, and files of any
  kind by content; results by folder or by kind; recovered
  files checked, and damaged documents, PDFs and pictures repaired; RAID
  arrays with intact metadata opened read-only, also degraded.
- Recover Files searches at two depths: Quick Scan (deleted files with their
  names, in seconds) and Deep Scan (the whole drive; can be limited to
  photos, video, music, documents or archives, keep damaged files, or keep
  unrecognised data). A search is kept in one file that reopens without
  searching again, also on another computer; the folder to recover into is
  chosen when recovering. Warnings come before notes and open on a click.
- Fixed: the stress test's temperature warning lost its last line.
- After a format, the files inside the folders of a drive that was FAT32 or
  exFAT come back by name too. NTFS written by Linux's newer driver (ntfs3,
  now the default on Fedora) is read as well.
- RAID 0 and RAID 5 whose own record is lost: how the drives fit together is
  worked out from the filesystem on them, and the array is opened read-only,
  also with a drive missing.
- Volumes the running system uses, and Windows volumes left hibernated or
  encrypted, are greyed out or refused with what to do about it.
- Recovery stick (Tools menu): turns a USB stick into a small system, put
  together from this computer's own kernel, Python, Qt and disk tools, that
  starts any UEFI computer straight into the Disk Utility - also with Secure
  Boot on, through the distribution's signed boot loader. On the stick,
  changes are prepared first and shown on the drives as they will be, and
  made only by Apply Changes; this is the way to clone or resize the drive
  a system runs from.
- Clone: onto a larger drive, the last partition and its filesystem can be
  enlarged into the free space once the copy is checked.
- Fixed: resizing or moving a partition on an MBR drive larger than 2 TiB
  failed late, inside sfdisk, instead of being kept within the 2 TiB an MBR
  can describe.
- A live USB system's own stick is treated as part of the running system,
  so it can't be formatted from the AppImage running on it.
- Changes go through a second small root helper authorised with polkit. It
  refuses the volumes the running system uses, refuses a device that was
  swapped for another after it was selected, and reads every result back
  before reporting success. One prompt installs it together with the fan
  helper; `--install-helpers` does the same from a terminal.
- "KSysSupervisor Disk Utility" in the right-click menu Plasma shows for a
  drive, a "Disk Utility" entry on drives in the tree and the tiles, and
  `--disk-utility [DEVICE]` to open it on its own.
- While a disk operation runs, Details shows each step as the tool reports
  it ("Writing inode tables: 412/924"), with the amount written, the speed
  and a log. If a drive stops answering for a minute, a warning appears with
  what the system reported about the drive and what is safe to do, plus a
  desktop notification when the window is in the background.
- Fixed: in Format and the other disk dialogs, a warning that appeared after
  a choice was made was squeezed into one line, along with the text above it,
  until it was expanded.
- Fixed: a device name given exactly the room it asked for could still be
  shortened with an ellipsis.
- Fixed: after the distribution moved to a new Python version (for example
  Fedora 45, Python 3.15), `install.sh` and updates kept the old virtual
  environment, whose installed packages the new Python no longer finds. It
  is now made again.
- Markdown viewer (Tools menu, `--markdown FILE`, and "Open With" for `.md`
  files): shows notes the way Obsidian does - callouts with their icons,
  `[[links]]` and `![[embeds]]` found anywhere in the vault, #tags,
  highlights, tasks, footnotes, tables, code in colour, the properties block,
  and with Qt WebEngine Mermaid diagrams and LaTeX math. View, and Edit (the
  text on the left, a preview that follows it as you type on the right); ticking a task
  in the preview ticks it in the file; follows changes made by other programs;
  find, zoom, back and forward, export to PDF. Help can make it the default
  for Markdown files.
- The Markdown viewer treats every note as untrusted: HTML is rebuilt from
  an allowlist, the page forbids foreign script and makes no network request
  (pictures from the internet are an option, off by default), nothing is
  stored by the preview, links never start programs or scripts, and deeply
  nested or pathological notes are cut short instead of freezing the window.
- Updates and helper installation as root: root now takes its own copy of
  what it is about to install and checks it against the checksum made before
  the password prompt, so files swapped while the prompt is open are refused.
  Only release files of this project's repository are downloaded; a download
  that is cut short, too large or too slow is given up; two copies cannot
  update at once; a new AppImage is on the disk for certain before the old
  one is deleted.
- `install.sh`: dependencies are installed before the new files are swapped
  in, so a failed download leaves the old version working; a system-wide
  install is readable by everyone whatever the caller's umask; as root, pip
  takes ready-made packages only and ignores the environment's
  configuration; a home folder with spaces, quotes, `$` or `%` in its name
  no longer breaks the launcher or the menu entries. `uninstall.sh` removes
  another user's files as that user, and checks before reporting success.
- Building: the AppImage's interpreter, packing tool and every Python
  package are pinned by checksum; a release archive packs to the same bytes
  every time; a partial build can no longer be written into `release/`.
- The log file is private to the user and is rotated while the application
  runs, not only when it starts.
- Where the system does not allow the web engine's sandbox (Ubuntu 24.04
  and later), the Markdown viewer shows diagrams and math as their source
  instead of failing to start, and offers to run the engine without the
  sandbox after explaining the risk and asking for it to be accepted.
- Fixed: rescuing a failing drive to an image wrote the image's map file,
  as root, to whatever its name led to, and then gave the file found there
  to the user - a link left at that name could have a system file
  overwritten or handed over. The image and the map are now opened as the
  user, links and other files refused, and ddrescue writes only to those
  open files. The disk helper's work as the user now also drops root's
  groups.
- Updates are no longer installed without asking: a new release is shown
  and installed when you say so. **Help → Install Updates Automatically**
  turns the old behaviour back on.
- Releases now come in three editions, each as an AppImage and a Python
  archive: Standard (no Markdown viewer; the same names as before, so
  existing copies keep updating), Markdown, and Markdown + engine (with Qt
  WebEngine bundled). The updater keeps each copy on its own edition.

## 1.0.0

First public release.

- Hardware monitor for Linux: temperatures, fans, voltages, clocks, power,
  utilisation and memory for CPU, GPU (AMD, NVIDIA, Intel), mainboard, RAM,
  drives and battery, in a classic tree or a tile layout.
- Live graphs of any reading, and File > Save Monitoring Data.
- Manual fan control through a small root helper authorised with polkit; every
  fan goes back to automatic control when the app exits, even if it crashes.
- CPU, memory and GPU stress test with an automatic temperature limit.
- Hardware setup tips for sensors that need a kernel module.
- Update check at startup (can be turned off) and on demand in
  Help > Check for Updates; updates install themselves, verified against the
  release's checksums, and keep your settings.
