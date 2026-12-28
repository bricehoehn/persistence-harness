"""QEMU/HVF hardware equivalent of the Windows WHPX guest."""
from pathlib import Path
import subprocess


def command(root, disk, run, port, cpus, memory):
    fw = root / 'qemu/share/qemu'
    args = [str(root/'qemu/bin/qemu-system-aarch64'), '-name', 'Persistence Harness',
            '-L',str(fw), '-nodefaults','-no-user-config','-machine','virt,accel=hvf',
            '-cpu','host','-smp',str(cpus),'-m',str(memory),'-rtc','base=utc',
            '-display','none','-device','virtio-gpu-pci,xres=1280,yres=800',
            '-device','qemu-xhci','-device','usb-kbd','-device','usb-tablet',
            '-drive',f'if=pflash,format=raw,readonly=on,file={fw}/edk2-aarch64-code.fd',
            '-drive',f'if=pflash,format=raw,snapshot=on,file={fw}/edk2-aarch64-vars.fd',
            '-drive',f'file={disk},if=virtio,format=qcow2,discard=unmap',
            '-netdev',f'user,id=net0,restrict=on,ipv6=off,hostfwd=tcp:127.0.0.1:{port}-:22',
            '-device','virtio-net-pci,netdev=net0',
            '-no-reboot']
    for name in ('qmp','control','view'):
        path = run / (name+'.sock')
        if len(bytes(path)) >= 104:
            raise ValueError('The machine folder path is too long for a control socket')
        args += ['-qmp',f'unix:{path},server=on,wait=off']
    return args


def ssh(root, port, account, script, timeout=6):
    key = {'harness':'harness-account_ed25519','user':'harness_ed25519'}[account]
    return subprocess.run(['/usr/bin/ssh','-F','none','-p',str(port),
        '-i',str(root/'keys'/key),'-o','IdentitiesOnly=yes','-o','IdentityAgent=none',
        '-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=3',
        '-o',f'UserKnownHostsFile="{root}/keys/known_hosts"','-o','GlobalKnownHostsFile=none',
        '--',account+'@127.0.0.1',script],stdin=subprocess.DEVNULL,capture_output=True,
        timeout=timeout,text=True)
