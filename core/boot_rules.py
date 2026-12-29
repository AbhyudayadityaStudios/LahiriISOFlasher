"""Which settings are allowed, so the UI never offers a choice that would fail."""
import os
import sys

ISO_IMAGE = "ISO Image (Please Select)"
NON_BOOTABLE = "Non-Bootable"
UEFI_NTFS = "UEFI:NTFS"
SUPER_FLOPPY = "Super Floppy Disk"

# Boot code for Non-Bootable drives. GPT needs none.
PLAIN_BOOTCODE = {"MBR": "MBR.bin", SUPER_FLOPPY: "Super-Floppy-Disk.bin"}

FAT32_LIMIT = 32 * 1024 ** 3  # Windows will not format anything larger as FAT32
MAX_LABEL = 11
_BAD_LABEL_CHARS = set('\\/:*?"<>|+,;=[].\r\n\t')
_BIOS = "BIOS (or UEFI-CSM)"


def _rule(schemes, filesystems, target, bootcode=None, files=None):
    return {"schemes": schemes, "filesystems": filesystems, "target": target,
            "bootcode": bootcode, "files": files}


# Dropdown order. bootcode is in res/boot, files is a folder in res/additional.
RULES = {
    NON_BOOTABLE: _rule(["MBR", "GPT", SUPER_FLOPPY], ["FAT32", "NTFS", "UDF", "exFAT"], "BIOS or UEFI"),
    ISO_IMAGE: _rule(["MBR"], ["FAT32"], "BIOS or UEFI"),
    "MS-DOS": _rule(["MBR"], ["FAT32"], _BIOS, "MS-DOS.bin", "MS-DOS"),
    "FreeDOS": _rule(["MBR"], ["FAT32"], _BIOS, "FreeDOS.bin", "FreeDOS"),
    "Syslinux v4.07": _rule(["MBR"], ["FAT32"], _BIOS, "Syslinux-v4.07.bin", "Syslinux/4.07"),
    "Syslinux v6.04": _rule(["MBR"], ["FAT32", "NTFS"], _BIOS, "Syslinux-v6.04.bin", "Syslinux/6.04"),
    "ReactOS": _rule(["MBR"], ["FAT32"], _BIOS, "ReactOS.bin"),
    "Grub v2.16": _rule(["MBR"], ["FAT32", "NTFS"], _BIOS, "Grub-v2.16.bin"),
    "Grub4DOS v0.4.6a": _rule(["MBR"], ["FAT32", "NTFS"], _BIOS, "Grub4DOS-v0.4.6a.bin", "Grub4DOS"),
    UEFI_NTFS: _rule(["MBR", "GPT"], ["NTFS", "exFAT"], "UEFI (non-CSM)", "UEFI-NTFS.img"),
}


# file system: (smallest, largest, default) cluster size in bytes. UDF has no choice.
CLUSTERS = {
    "FAT32": (8192, 65536, 16384),
    "NTFS": (512, 65536, 4096),
    "exFAT": (512, 32 * 1024 ** 2, 32768),
}
FAT32_MIN_CLUSTERS = 65525  # with fewer, the volume cannot be FAT32


def _size_name(size):
    if size < 16384:
        return f"{size} Bytes"
    if size < 1024 ** 2:
        return f"{size // 1024} kB"
    return f"{size // 1024 ** 2} MB"


def cluster_choices(file_system, drive_bytes=0):
    """Return ({label: bytes}, default label). UDF gives ({"(Default)": None}, "(Default)")."""
    if file_system not in CLUSTERS:
        return {"(Default)": None}, "(Default)"
    size, largest, default = CLUSTERS[file_system]
    sizes = []
    while size <= largest:
        # drive_bytes of 0 means no drive has been chosen yet
        if file_system != "FAT32" or not drive_bytes or drive_bytes // size >= FAT32_MIN_CLUSTERS:
            sizes.append(size)
        size *= 2
    if not sizes:
        return {}, ""
    if default not in sizes:  # small drive: use the largest that fits
        default = sizes[-1]
    names = {s: _size_name(s) + (" (Default)" if s == default else "") for s in sizes}
    return {names[s]: s for s in sizes}, names[default]


def resource(*parts):
    """Path inside res, which sits beside the .exe or in the project folder."""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "res", *parts)


def filesystems_for(boot_method, drive_bytes):
    return [fs for fs in RULES[boot_method]["filesystems"]
            if fs != "FAT32" or (drive_bytes <= FAT32_LIMIT and cluster_choices(fs, drive_bytes)[0])]


def clean_label(text):
    return "".join(c for c in text if c not in _BAD_LABEL_CHARS)[:MAX_LABEL]


def block_reason(boot_method, scheme, file_system, volume_name, iso_path, drive_bytes):
    """Return why flashing cannot start yet, or None if it can."""
    rule = RULES.get(boot_method)
    if rule is None or scheme not in rule["schemes"]:
        return "Choose a boot method and partition scheme."
    if not filesystems_for(boot_method, drive_bytes):
        return f"{boot_method} needs FAT32, so use a drive of 32 GB or smaller."
    if file_system not in filesystems_for(boot_method, drive_bytes):
        return "Choose a file system."
    if rule["bootcode"] and not os.path.isfile(resource("boot", rule["bootcode"])):
        return f"Add res/boot/{rule['bootcode']} to use {boot_method}."
    if boot_method == NON_BOOTABLE:
        code = PLAIN_BOOTCODE.get(scheme)
        if code and not os.path.isfile(resource("boot", code)):
            return f"res/boot/{code} is missing."
    if rule["files"] and not os.path.isdir(resource("additional", rule["files"])):
        return f"res/additional/{rule['files']} is missing."
    if boot_method == ISO_IMAGE:
        if not (iso_path and os.path.isfile(iso_path)):
            return "Select an ISO file."
        if os.path.getsize(iso_path) > drive_bytes:
            return "The ISO is larger than the drive."
    if not volume_name.strip() or volume_name != clean_label(volume_name):
        return "Enter a volume name."
    return None
