import os
import subprocess
import tempfile
import time

from core import boot_rules
from core.boot_rules import (ISO_IMAGE, NON_BOOTABLE, UEFI_NTFS, SUPER_FLOPPY,
                             PLAIN_BOOTCODE, RULES, resource)

SECTOR = 512
BOOT_CODE_BYTES = 440  # after this come the disk signature and partition table
FAT32_MAX_FILE = 4 * 1024 ** 3 - 1
SWM_SIZE_MB = 3800
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ISOFlasher:
    def __init__(self):
        self.progress_callback = None

    def flash_iso(self, boot_method, iso_path, drive_letter, volume_name, partition_scheme,
                  target_system, file_system, progress_callback=None, cluster_size=None):
        """Verify, format, write boot code, copy files, then set the active flag."""
        self.progress_callback = progress_callback
        try:
            # 1. Verify inputs before anything is touched
            self._progress(5, "Checking inputs...")
            disk, size = self._get_disk(drive_letter)
            reason = boot_rules.block_reason(boot_method, partition_scheme, file_system,
                                             volume_name, iso_path, size)
            if reason:
                raise Exception(reason)
            if cluster_size not in [None, *boot_rules.cluster_choices(file_system, size)[0].values()]:
                raise Exception("That cluster size is not allowed for this file system and drive")
            rule = RULES[boot_method]

            # 2. Format
            self._progress(10, "Formatting the drive...")
            if partition_scheme == SUPER_FLOPPY:
                self._format_super_floppy(disk, drive_letter, volume_name, file_system, cluster_size)
            else:
                self._format(disk, size, drive_letter, volume_name, partition_scheme,
                             file_system, boot_method == UEFI_NTFS, cluster_size)

            # 3. Boot code
            if boot_method == UEFI_NTFS:
                self._progress(40, "Writing the UEFI:NTFS partition...")
                self._write_uefi_ntfs(disk, resource("boot", rule["bootcode"]))
            elif rule["bootcode"]:
                self._progress(40, "Writing boot code...")
                self._write_boot_code(disk, resource("boot", rule["bootcode"]))
            elif boot_method == NON_BOOTABLE and partition_scheme == "MBR":
                self._progress(40, "Writing the MBR...")
                self._write_boot_code(disk, resource("boot", PLAIN_BOOTCODE["MBR"]))
            elif partition_scheme == SUPER_FLOPPY and file_system == "FAT32":
                # This file is a FAT32 boot sector; on other file systems it would destroy them
                self._progress(40, "Writing the boot sector...")
                self._write_boot_code(disk, resource("boot", PLAIN_BOOTCODE[SUPER_FLOPPY]),
                                      super_floppy=True)

            # 4. Files
            if boot_method == ISO_IMAGE:
                self._write_iso(iso_path, disk, drive_letter)
            elif rule["files"]:
                self._progress(60, "Copying boot files...")
                self._robocopy(resource("additional", rule["files"]), f"{drive_letter}:\\")

            # 5. Active flag: only BIOS booting from MBR needs it
            if partition_scheme == "MBR" and boot_method not in (NON_BOOTABLE, UEFI_NTFS):
                self._progress(90, "Marking the partition active...")
                self._diskpart(f"select disk {disk}\nselect partition 1\nactive")

            self._progress(100, "Finished")
            return True
        except Exception as e:
            self._progress(0, f"Error: {e}")
            raise

    def _progress(self, percent, status):
        if self.progress_callback:
            self.progress_callback(percent, status)

    def _run(self, args, timeout=180):
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                              creationflags=NO_WINDOW)

    def _powershell(self, command, timeout=60):
        result = self._run(["powershell", "-NoProfile", "-Command", command], timeout)
        if result.returncode != 0:
            raise Exception(result.stderr.strip() or "PowerShell command failed")
        return result.stdout.strip()

    def _get_disk(self, drive_letter):
        """Return (disk number, size in bytes). Raise rather than guess."""
        if len(drive_letter) != 1 or not drive_letter.isalpha():
            raise Exception("Invalid drive letter")
        parts = self._powershell(
            f"Get-Partition -DriveLetter {drive_letter} -ErrorAction Stop | Get-Disk | "
            'ForEach-Object { "$($_.Number) $($_.Size) $($_.IsBoot) $($_.IsSystem)" }').split()
        if len(parts) != 4 or not parts[0].isdigit() or not parts[1].isdigit():
            raise Exception("Could not identify the disk; nothing was changed")
        if parts[2:] != ["False", "False"]:
            raise Exception("Refusing to touch a system or boot disk")
        return int(parts[0]), int(parts[1])

    def _diskpart(self, commands):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
            f.write(commands + "\nexit\n")
            script = f.name
        try:
            result = self._run(["diskpart", "/s", script], timeout=600)
            if result.returncode != 0:
                raise Exception(f"diskpart failed: {result.stdout.strip()[-300:]}")
        finally:
            os.unlink(script)

    def _format(self, disk, size, letter, label, scheme, file_system, add_boot_partition, cluster_size=None):
        lines = [f"select disk {disk}", "clean", f"convert {scheme.lower()} noerr"]
        if add_boot_partition:
            # Leave room at the end for the 1 MB UEFI:NTFS partition
            lines.append(f"create partition primary size={size // 1024 ** 2 - 4}")
        else:
            lines.append("create partition primary")
        unit = f" unit={cluster_size}" if cluster_size else ""
        lines += [f'format fs={file_system.lower()} label="{label}"{unit} quick',
                  f"assign letter={letter}"]
        if add_boot_partition:
            partition_type = " id=ef" if scheme == "MBR" else ""
            lines.append(f"create partition primary size=1{partition_type}")
        self._diskpart("\n".join(lines))
        time.sleep(3)
        if not os.path.exists(f"{letter}:\\"):
            raise Exception("The drive did not come back after formatting")

    def _format_super_floppy(self, disk, letter, label, file_system, cluster_size=None):
        """Remove the partition table, then format the whole drive."""
        self._diskpart(f"select disk {disk}\nclean\nrescan")
        time.sleep(3)
        unit = []
        if cluster_size:  # format.com takes 16K and up with a suffix
            if cluster_size >= 1024 ** 2:
                unit = [f"/A:{cluster_size // 1024 ** 2}M"]
            elif cluster_size >= 16384:
                unit = [f"/A:{cluster_size // 1024}K"]
            else:
                unit = [f"/A:{cluster_size}"]
        result = self._run(["format.com", f"{letter}:", f"/FS:{file_system}", f"/V:{label}",
                            "/Q", "/X", "/Y", *unit], timeout=600)
        if result.returncode != 0:
            raise Exception(f"format failed: {result.stdout.strip()[-300:]}")
        offset = self._powershell(f"(Get-Partition -DriveLetter {letter}).Offset")
        if offset != "0":
            raise Exception("Windows did not format the drive as a Super Floppy Disk")

    def _dd(self, source, destination, *options):
        result = self._run([resource("cygwin", "dd.exe"), f"if={source}", f"of={destination}",
                            f"bs={SECTOR}", *options])
        if result.returncode != 0:
            raise Exception(f"dd failed: {result.stderr.strip()[-300:]}")

    def _write_boot_code(self, disk, bootcode, super_floppy=False):
        """Write 512 bytes to sector 0, keeping the values that describe this drive."""
        device = rf"\\.\PHYSICALDRIVE{disk}"
        with open(bootcode, "rb") as f:
            # An ISO holds its boot code in the first sector; a .bin file is one sector
            code = f.read(SECTOR if bootcode.lower().endswith(".iso") else -1)
        if len(code) != SECTOR or code[-2:] != b"\x55\xaa":
            raise Exception("Boot code file is not a 512 byte boot sector")
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "sector.bin").replace("\\", "/")
            self._dd(device, path, "count=1")
            with open(path, "rb") as f:
                sector = f.read()
            if len(sector) != SECTOR:
                raise Exception("Could not read the first sector")
            with open(path, "wb") as f:
                if super_floppy:  # keep the file system parameters (bytes 3 to 89)
                    f.write(code[:3] + sector[3:90] + code[90:])
                else:  # keep the disk signature and partition table
                    f.write(code[:BOOT_CODE_BYTES] + sector[BOOT_CODE_BYTES:510] + code[510:])
            self._dd(path, device, "count=1", "conv=notrunc")

    def _write_uefi_ntfs(self, disk, image):
        """Write the image inside the small last partition, not over the disk start."""
        offset, length = map(int, self._powershell(
            f"Get-Partition -DiskNumber {disk} | Sort-Object Offset | Select-Object -Last 1 | "
            'ForEach-Object { "$($_.Offset) $($_.Size)" }').split())
        image_size = os.path.getsize(image)
        if offset == 0 or offset % SECTOR or not image_size <= length <= 2 * 1024 ** 2:
            raise Exception("The UEFI:NTFS partition was not created as expected")
        self._dd(image.replace("\\", "/"), rf"\\.\PHYSICALDRIVE{disk}",
                 f"seek={offset // SECTOR}", "conv=notrunc")

    def _robocopy(self, source, destination, *options):
        # /A-:R stops files copied from an ISO staying read-only
        result = self._run(["robocopy", source, destination, "/E", "/A-:R", "/R:1", "/W:1",
                            *options], timeout=3600)
        if result.returncode >= 8:  # 0 to 7 mean success
            raise Exception(f"robocopy failed: {result.stdout.strip()[-300:]}")

    def _has_boot_code(self, iso_path):
        with open(iso_path, "rb") as f:
            sector = f.read(SECTOR)
        return (len(sector) == SECTOR and sector[510:] == b"\x55\xaa"
                and any(sector[:BOOT_CODE_BYTES]))

    def _write_iso(self, iso_path, disk, drive_letter):
        """Mount the ISO, write its boot code if it has any, then copy its files."""
        quoted = iso_path.replace("'", "''")
        try:
            self._progress(30, "Mounting the ISO...")
            iso_drive = self._powershell(
                f"(Mount-DiskImage -ImagePath '{quoted}' -PassThru | Get-Volume).DriveLetter")
            if len(iso_drive) != 1:
                raise Exception("Could not mount the ISO")
            source, destination = f"{iso_drive}:\\", f"{drive_letter}:\\"

            options = []
            if self._has_boot_code(iso_path):
                self._progress(40, "Writing the ISO's boot code...")
                self._write_boot_code(disk, iso_path)
            else:
                wim = os.path.join(source, "sources", "install.wim")
                if os.path.isfile(wim) and os.path.getsize(wim) > FAT32_MAX_FILE:
                    self._progress(45, "Splitting install.wim (this takes a while)...")
                    self._split_wim(wim, os.path.join(destination, "sources"))
                    options = ["/XF", wim]

            self._progress(60, "Copying files from the ISO...")
            self._robocopy(source, destination, *options)
        finally:
            self._powershell(f"Dismount-DiskImage -ImagePath '{quoted}' | Out-Null")

    def _split_wim(self, wim, folder):
        os.makedirs(folder, exist_ok=True)
        result = self._run(["dism", "/Split-Image", f"/ImageFile:{wim}",
                            f"/SWMFile:{os.path.join(folder, 'install.swm')}",
                            f"/FileSize:{SWM_SIZE_MB}"], timeout=3600)
        if result.returncode != 0:
            raise Exception(f"Splitting install.wim failed: {result.stdout.strip()[-300:]}")
