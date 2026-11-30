"""Перевірка бекенда Linux на штучному дереві sysfs/udev."""
import os
import sys

import pytest

from diskid.backend_linux import LinuxBackend
from diskid.model import NO_SERIAL_NOTE

# Імена файлів із двокрапкою і символьні посилання потребують POSIX-файлової системи.
pytestmark = pytest.mark.skipif(sys.platform.startswith("win"),
                                reason="штучне дерево sysfs потребує POSIX-файлової системи")

USB_HOST = "sys/devices/pci0000:00/0000:00:14.0/usb2"


def w(root, rel, text=""):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


def link(root, rel, target):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    os.symlink(target, p)


def add_disk(root, devdir, name, size_sectors, devnum, removable="0", scsi=None,
             partitions=(), udev=None):
    """devdir — каталог пристрою SCSI (той, що містить vendor/model)."""
    blk = devdir + "/block/" + name
    w(root, blk + "/size", "%d\n" % size_sectors)
    w(root, blk + "/removable", removable + "\n")
    w(root, blk + "/dev", devnum + "\n")
    link(root, blk + "/device", "../../../" + os.path.basename(devdir))
    for k, v in (scsi or {}).items():
        w(root, devdir + "/" + k, v + "\n")
    link(root, "sys/block/" + name, "../" + blk[len("sys/"):])
    for part in partitions:
        w(root, blk + "/" + part + "/partition", "1\n")
        link(root, "sys/class/block/" + part, "../../" + blk[len("sys/"):] + "/" + part)
    if udev:
        w(root, "run/udev/data/b" + devnum, "".join("E:%s=%s\n" % kv for kv in udev.items()))


@pytest.fixture
def fake_root(tmp_path):
    return build_tree(str(tmp_path))


def build_tree(root):
    root = os.path.realpath(root)
    os.makedirs(os.path.join(root, "sys/block"))

    # 1. Флешка Kingston (USB, знімна) з розділом sdb1, змонтованим у /media
    usb1 = USB_HOST + "/2-1"
    for k, v in dict(idVendor="0951", idProduct="1666", manufacturer="Kingston",
                     product="DataTraveler 3.0", serial="60A44C3FACC9E3B1B9C70B5D").items():
        w(root, usb1 + "/" + k, v + "\n")
    add_disk(root, usb1 + "/2-1:1.0/host6/target6:0:0/6:0:0:0", "sdb", 60555264, "8:16", "1",
             dict(vendor="Kingston", model="DataTraveler 3.0", rev="PMAP"),
             partitions=["sdb1"], udev={"ID_BUS": "usb",
                                        "ID_SERIAL_SHORT": "60A44C3FACC9E3B1B9C70B5D"})
    link(root, "dev/disk/by-label/KINGSTON", "../../sdb1")

    # 2. Зовнішній HDD WD Elements: USB-адаптер + диск SATA усередині (udev ata_id)
    usb2 = USB_HOST + "/2-2"
    for k, v in dict(idVendor="1058", idProduct="2621", manufacturer="Western Digital",
                     product="Elements 2621", serial="575836314137344A4B314A35").items():
        w(root, usb2 + "/" + k, v + "\n")
    add_disk(root, usb2 + "/2-2:1.0/host7/target7:0:0/7:0:0:0", "sdc", 3907024896, "8:32", "0",
             dict(vendor="WD", model="Elements 2621", rev="1026"),
             udev={"ID_BUS": "ata", "ID_SERIAL_SHORT": "WD-WX61A174JK1J",
                   "ID_MODEL_ENC": r"WDC\x20WD20SPZX-22UA7T0\x20\x20"})

    # 3. Безіменна флешка без серійного номера
    usb3 = USB_HOST + "/2-3"
    for k, v in dict(idVendor="090c", idProduct="1000", manufacturer=" ",
                     product="USB Flash Disk", serial="").items():
        w(root, usb3 + "/" + k, v + "\n")
    add_disk(root, usb3 + "/2-3:1.0/host8/target8:0:0/8:0:0:0", "sdd", 15728640, "8:48", "1",
             dict(vendor="General", model="USB Flash Disk", rev="1100"))

    # 4. Порожній кардрідер — має бути пропущений
    usb4 = USB_HOST + "/2-4"
    w(root, usb4 + "/idVendor", "0bda\n")
    w(root, usb4 + "/idProduct", "0129\n")
    add_disk(root, usb4 + "/2-4:1.0/host9/target9:0:0/9:0:0:0", "sde", 0, "8:64", "1",
             dict(vendor="Generic-", model="SD/MMC"))

    # 5. Внутрішній SSD SATA (модель у sysfs обрізана до 16 символів)
    add_disk(root, "sys/devices/pci0000:00/0000:00:17.0/ata1/host0/target0:0:0/0:0:0:0", "sda",
             976773168, "8:0", "0", dict(vendor="ATA", model="Samsung SSD 870"),
             partitions=["sda1", "sda2"],
             udev={"ID_BUS": "ata", "ID_SERIAL_SHORT": "S62ANJ0R123456A",
                   "ID_MODEL_ENC": r"Samsung\x20SSD\x20870\x20EVO\x20500GB"})

    # 6. NVMe
    ctrl = "sys/devices/pci0000:00/0000:00:1d.0/0000:3d:00.0/nvme/nvme0"
    for k, v in dict(model="Samsung SSD 970 EVO Plus 1TB", serial="S4EWNX0N123456",
                     firmware_rev="2B2QEXM7").items():
        w(root, ctrl + "/" + k, v + "\n")
    blk = ctrl + "/nvme0n1"
    w(root, blk + "/size", "1953525168\n")
    w(root, blk + "/removable", "0\n")
    w(root, blk + "/dev", "259:0\n")
    link(root, blk + "/device", "../../nvme0")
    link(root, "sys/block/nvme0n1", "../" + blk[len("sys/"):])

    # loop-пристрій — має бути пропущений
    w(root, "sys/devices/virtual/block/loop0/size", "1000\n")
    link(root, "sys/block/loop0", "../devices/virtual/block/loop0")

    w(root, "proc/self/mounts",
      "/dev/sda2 / ext4 rw 0 0\n/dev/sdb1 /media/user/KINGSTON vfat rw 0 0\n"
      "/dev/sda1 /boot/efi vfat rw 0 0\nproc /proc proc rw 0 0\n")
    return root


def test_mountinfo_dev_root(fake_root):
    """Корінь, змонтований як /dev/root, визначається за номером пристрою major:minor."""
    sda2 = "devices/pci0000:00/0000:00:17.0/ata1/host0/target0:0:0/0:0:0:0/block/sda/sda2"
    link(fake_root, "sys/dev/block/8:2", "../../" + sda2)
    w(fake_root, "proc/self/mountinfo",
      "22 1 8:2 / / rw,relatime shared:1 - ext4 /dev/root rw\n"
      "40 22 0:5 / /proc rw - proc proc rw\n"
      "60 22 8:17 / /media/user/KINGSTON\\040USB rw - vfat /dev/sdb1 rw\n")
    devs = by_path(LinuxBackend(fake_root).scan())
    assert devs["/dev/sda"].volumes == ["/"]
    assert devs["/dev/sdb"].volumes == ["/media/user/KINGSTON USB"]  # мітка вже є в шляху


def by_path(devices):
    return {d.path: d for d in devices}


def test_scan(fake_root):
    devs = by_path(LinuxBackend(fake_root).scan())
    assert set(devs) == {"/dev/sda", "/dev/sdb", "/dev/sdc", "/dev/sdd", "/dev/nvme0n1"}

    k = devs["/dev/sdb"]
    assert (k.brand, k.model, k.serial) == ("Kingston", "DataTraveler 3.0",
                                            "60A44C3FACC9E3B1B9C70B5D")
    assert k.bus == "USB" and k.external and k.serial_note == ""
    assert k.volumes == ["/media/user/KINGSTON"]

    wd = devs["/dev/sdc"]
    assert (wd.brand, wd.model, wd.serial) == ("Western Digital", "Elements 2621",
                                               "575836314137344A4B314A35")
    assert ("С/н диска всередині адаптера", "WD-WX61A174JK1J") in wd.extra
    assert ("Модель диска всередині адаптера", "WDC WD20SPZX-22UA7T0") in wd.extra
    assert wd.external

    g = devs["/dev/sdd"]
    assert g.brand == "" and g.serial == "" and g.serial_note == NO_SERIAL_NOTE

    s = devs["/dev/sda"]
    assert (s.brand, s.model, s.serial, s.bus) == ("Samsung", "Samsung SSD 870 EVO 500GB",
                                                   "S62ANJ0R123456A", "SATA")
    assert not s.external
    assert sorted(s.volumes) == ["/", "/boot/efi"]

    n = devs["/dev/nvme0n1"]
    assert (n.brand, n.serial, n.bus, n.revision) == ("Samsung", "S4EWNX0N123456", "NVMe",
                                                      "2B2QEXM7")


def test_signature_changes_on_new_disk(fake_root):
    b = LinuxBackend(fake_root)
    s1 = b.signature()
    usb = USB_HOST + "/2-5"
    w(fake_root, usb + "/idVendor", "0781\n")
    w(fake_root, usb + "/idProduct", "5581\n")
    w(fake_root, usb + "/serial", "4C530001230101109412\n")
    add_disk(fake_root, usb + "/2-5:1.0/host10/target10:0:0/10:0:0:0", "sdf", 120000000,
             "8:80", "1", dict(vendor=" USB", model=" SanDisk 3.2Gen1"))
    assert b.signature() != s1
    d = by_path(b.scan())["/dev/sdf"]
    assert d.brand == "SanDisk" and d.serial == "4C530001230101109412"
