"""Offline Apple Silicon build of the same Debian desktop as vm/build."""
import hashlib, os, shutil, subprocess, sys, tempfile
from pathlib import Path
from vm.build import make_initrd

DVD_HASH = '436bd926f9108f2bada52ef559b516fc939ed1d7a5e724820dcb54bef07f5bc5a998a0071f1cc368cee491c0e77e45a85ce06c3748a16efa87f8234475478c1b'

def run(*args, **kw):
    subprocess.run(args, check=True, **kw)

def build(root, dvd, port, zone):
    os.umask(0o077)
    with dvd.open('rb') as f:
        if hashlib.file_digest(f,'sha512').hexdigest() != DVD_HASH:
            raise ValueError('Expected the verified Debian 13.8 arm64 DVD-1')
    clean = root/'disks/clean.qcow2'
    if clean.exists() or (root/'keys').exists():
        raise FileExistsError('A machine already exists')
    import certifi
    for name in ('run','logs/egress','disk','disks','egress-python'):
        (root/name).mkdir(parents=True,exist_ok=True)
    shutil.copyfile(certifi.where(),root/'egress-python/cacert.pem')
    bins = root/'qemu/bin'
    fw = root/'qemu/share/qemu'
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        keys = work/'keys'
        keys.mkdir()
        run('bsdtar','-xf',dvd,'install.a64/vmlinuz','install.a64/initrd.gz',cwd=work)
        for name in ('harness_ed25519','harness-account_ed25519','vm_host_ed25519'):
            run('/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-C',name,'-f',keys/name)
        kind, key = (keys/'vm_host_ed25519.pub').read_text().split()[:2]
        (keys/'known_hosts').write_text(f'[127.0.0.1]:{port} {kind} {key}\n')
        original = make_initrd.HERE
        for file in ('setup.sh','add_harness_account.sh','preseed.cfg'):
            text = (original/file).read_text().replace('linux-image-amd64','linux-image-arm64').replace('ttyS0','ttyAMA0')
            if file == 'preseed.cfg':
                text += '\nd-i partman-efi/non_efi_system boolean true\nd-i grub-installer/force-efi-extra-removable boolean true\n'
            (work/file).write_text(text)
        make_initrd.HERE = work
        try:
            stamp = make_initrd.write_initrd(work/'install.a64/initrd.gz',work/'answers.gz',keys,zone)
        finally:
            make_initrd.HERE = original
        image = work/'disk.qcow2'
        run(bins/'qemu-img','create','-q','-f','qcow2', image,'64G')
        shutil.copyfile(fw/'edk2-aarch64-vars.fd',work/'vars.fd')
        log = root/'logs/install-serial.log'
        run(bins/'qemu-system-aarch64','-L',fw,'-name','guest-build','-nodefaults','-no-user-config',
            '-machine','virt,accel=hvf','-cpu','host','-smp','4','-m','3072','-no-reboot',
            '-nic','none','-display','none','-device','virtio-gpu-pci,xres=1280,yres=800',
            '-drive',f'if=pflash,format=raw,readonly=on,file={fw}/edk2-aarch64-code.fd',
            '-drive','if=pflash,format=raw,file=vars.fd',
            '-drive','file=disk.qcow2,if=virtio,format=qcow2,discard=unmap',
            '-device','virtio-scsi-pci','-drive',f'if=none,id=dvd,file={dvd},media=cdrom,readonly=on',
            '-device','scsi-cd,drive=dvd','-kernel','install.a64/vmlinuz','-initrd','answers.gz',
            '-append','auto=true priority=critical language=en country=US locale=en_US.UTF-8 keymap=us console=ttyAMA0,115200n8',
            '-serial',f'file:{log}',cwd=work,timeout=2400)
        if ('setup-done-'+stamp).encode() not in log.read_bytes():
            raise RuntimeError('Missing guest setup receipt')
        run(bins/'qemu-img','check',image)
        keys.rename(root/'keys')
        image.rename(clean)

if __name__ == '__main__':
    build(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), int(sys.argv[3]), sys.argv[4])
