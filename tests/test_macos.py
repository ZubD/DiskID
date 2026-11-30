"""Розбір виводу ioreg/diskutil на штучних даних (запускається на будь-якій ОС)."""
import plistlib

from diskid.backend_macos import (_load_plist, build_devices, parse_block_devices,
                                  parse_diskutil_list, parse_usb_devices)


def media(bsd, size, removable=False, children=()):
    return {"IOObjectClass": "IOMedia", "IORegistryEntryName": "x Media", "BSD Name": bsd,
            "Whole": True, "Size": size, "Removable": removable, "Ejectable": removable,
            "IORegistryEntryChildren": list(children)}


def block_root(vendor, product, serial, interconnect, location, m):
    dc = {"Vendor Name": vendor, "Product Name": product, "Product Revision Level": "1.00"}
    if serial:
        dc["Serial Number"] = serial
    return {"IOObjectClass": "IOBlockStorageServices", "Device Characteristics": dc,
            "Protocol Characteristics": {"Physical Interconnect": interconnect,
                                         "Physical Interconnect Location": location},
            "IORegistryEntryChildren": [{"IOObjectClass": "IOBlockStorageDriver",
                                         "IORegistryEntryChildren": [m]}]}


APFS_INNER = {"IOObjectClass": "IOMedia", "BSD Name": "disk0s2", "Whole": False, "Size": 1,
              "IORegistryEntryChildren": [media("disk3", 494384795648)]}

BLOCK = [
    block_root("Kingston", "DataTraveler 3.0", None, "USB", "External",
               media("disk4", 31004295168, True)),
    block_root("WD", "Elements 2621", "WD-WX61A174JK1J", "USB", "External",
               media("disk5", 2000365289472)),
    block_root("Apple", "APPLE SSD AP0512Z", "0ba0123456789abc", "Apple Fabric", "Internal",
               media("disk0", 500277790720, children=[APFS_INNER])),
    block_root("Apple", "Disk Image", None, "Virtual Interface", "File",
               media("disk6", 1000000)),
]

USB = [{
    "IOObjectClass": "IOUSBHostDevice", "idVendor": 0x2109, "USB Product Name": "USB2.0 Hub",
    "IORegistryEntryChildren": [
        {"IOObjectClass": "IOUSBHostDevice", "idVendor": 0x0951,
         "USB Vendor Name": "Kingston", "USB Product Name": "DataTraveler 3.0",
         "USB Serial Number": "60A44C3FACC9E3B1B9C70B5D",
         "IORegistryEntryChildren": [BLOCK[0]]},
        {"IOObjectClass": "IOUSBHostDevice", "idVendor": 0x1058,
         "kUSBVendorString": "Western Digital", "kUSBProductString": "Elements 2621",
         "kUSBSerialNumberString": "575836314137344A4B314A35",
         "IORegistryEntryChildren": [BLOCK[1]]},
    ]}]

DISKUTIL = plistlib.dumps({"AllDisksAndPartitions": [
    {"DeviceIdentifier": "disk0", "Partitions": [{"DeviceIdentifier": "disk0s2"}]},
    {"DeviceIdentifier": "disk3", "APFSPhysicalStores": [{"DeviceIdentifier": "disk0s2"}],
     "APFSVolumes": [{"VolumeName": "Macintosh HD", "MountPoint": "/"}]},
    {"DeviceIdentifier": "disk4", "Partitions": [
        {"DeviceIdentifier": "disk4s1", "VolumeName": "KINGSTON", "MountPoint": "/Volumes/KINGSTON"}]},
    {"DeviceIdentifier": "disk5", "Partitions": [
        {"DeviceIdentifier": "disk5s1", "VolumeName": "EFI"},
        {"DeviceIdentifier": "disk5s2", "VolumeName": "Elements", "MountPoint": "/Volumes/Elements"}]},
    {"DeviceIdentifier": "disk6", "VolumeName": "Installer", "MountPoint": "/Volumes/Installer"},
]})


def test_full_pipeline():
    block = parse_block_devices(_load_plist(plistlib.dumps(BLOCK)))
    assert "disk3" not in block  # синтезований APFS-диск не є фізичним
    usb = parse_usb_devices(_load_plist(plistlib.dumps(USB)))
    physical, volumes = parse_diskutil_list(DISKUTIL)
    assert physical == ["disk0", "disk4", "disk5", "disk6"]
    devs = {d.path: d for d in build_devices(block, usb, physical, volumes)}
    assert set(devs) == {"/dev/disk0", "/dev/disk4", "/dev/disk5"}  # образ .dmg відкинуто

    k = devs["/dev/disk4"]
    assert (k.brand, k.model, k.serial, k.bus) == ("Kingston", "DataTraveler 3.0",
                                                   "60A44C3FACC9E3B1B9C70B5D", "USB")
    assert k.external and k.volumes == ["/Volumes/KINGSTON"]

    wd = devs["/dev/disk5"]
    assert wd.brand == "Western Digital" and wd.serial == "575836314137344A4B314A35"
    assert ("С/н диска всередині адаптера", "WD-WX61A174JK1J") in wd.extra
    assert wd.volumes == ["«EFI»", "/Volumes/Elements"]

    a = devs["/dev/disk0"]
    assert (a.brand, a.serial, a.external) == ("Apple", "0ba0123456789abc", False)
    assert a.volumes == ["/ «Macintosh HD»"]


def test_apfs_snapshot_mount():
    data = plistlib.dumps({"AllDisksAndPartitions": [
        {"DeviceIdentifier": "disk0", "Partitions": [{"DeviceIdentifier": "disk0s2"}]},
        {"DeviceIdentifier": "disk3", "APFSPhysicalStores": [{"DeviceIdentifier": "disk0s2"}],
         "APFSVolumes": [
             {"VolumeName": "Macintosh HD", "MountedSnapshots": [
                 {"SnapshotBSD": "disk3s1s1", "SnapshotMountPoint": "/"}]},
             {"VolumeName": "Macintosh HD - Data", "MountPoint": "/System/Volumes/Data"}]}]})
    physical, volumes = parse_diskutil_list(data)
    assert physical == ["disk0"]
    assert volumes["disk0"] == ["/ «Macintosh HD»", "/System/Volumes/Data «Macintosh HD - Data»"]


def test_single_dict_plist():
    assert len(_load_plist(plistlib.dumps(BLOCK[0]))) == 1
    assert _load_plist(b"") == []
