#!/usr/bin/env python3
"""Build idroid-fairplayd (tiann/iauth, GPL-3.0-or-later) as an arm64 iOS LaunchDaemon.

The daemon is added to the runtime addon (NGPUADD2) under bin/ and its LaunchDaemon
plist is merged into the signed launchd cache, so it starts on boot and serves the
offline FairPlay IPA decrypt API on 127.0.0.1:6968.

Usage:
  build-fairplayd.py --cache-dir DIR --bin-out PATH --daemon-out DIR
"""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

IAUTH_REPO = 'https://github.com/tiann/iauth.git'
IAUTH_COMMIT = '52fdb7939d72b99c5a1fb01c8a909cb271d3f33d'  # v0.9.0
IAUTH_VERSION = '0.9.0'

DAEMON_PLIST = '''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
\t<key>EnablePressuredExit</key>
\t<false/>
\t<key>JetsamProperties</key>
\t<dict>
\t\t<key>ActiveSoftMemoryLimit</key>
\t\t<integer>256</integer>
\t\t<key>InactiveHardMemoryLimit</key>
\t\t<integer>192</integer>
\t\t<key>JetsamMemoryLimit</key>
\t\t<integer>256</integer>
\t\t<key>JetsamPriority</key>
\t\t<integer>100</integer>
\t</dict>
\t<key>KeepAlive</key>
\t<true/>
\t<key>Label</key>
\t<string>org.unixnu.fairplayd</string>
\t<key>ProcessType</key>
\t<string>Standard</string>
\t<key>ProgramArguments</key>
\t<array>
\t\t<string>/usr/libexec/idroid-fairplayd</string>
\t\t<string>--port</string>
\t\t<string>6968</string>
\t</array>
\t<key>RunAtLoad</key>
\t<true/>
\t<key>ThrottleInterval</key>
\t<integer>1</integer>
\t<key>UserName</key>
\t<string>root</string>
</dict>
</plist>
'''


def run(cmd, cwd=None, env=None):
    print('+', cmd if isinstance(cmd, str) else ' '.join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cache-dir', required=True)
    ap.add_argument('--bin-out', required=True)
    ap.add_argument('--daemon-out', required=True)
    ap.add_argument('--commit', default=IAUTH_COMMIT)
    args = ap.parse_args()

    cache = Path(args.cache_dir).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    src = cache / 'iauth'

    if not (src / 'src/idroid_fairplayd.mm').is_file() or not (src / '.git').is_dir():
        if src.exists():
            shutil.rmtree(src)
        run(['git', 'clone', '--filter=blob:none', IAUTH_REPO, str(src)])
    head = subprocess.run(['git', '-C', str(src), 'rev-parse', 'HEAD'],
                          capture_output=True, text=True).stdout.strip()
    if head != args.commit:
        # Resolve a short commit to a full SHA, then check it out.
        full = subprocess.run(['git', '-C', str(src), 'rev-parse', args.commit],
                              capture_output=True, text=True)
        if full.returncode != 0:
            run(['git', '-C', str(src), 'fetch', 'origin', args.commit])
            full = subprocess.run(['git', '-C', str(src), 'rev-parse', 'FETCH_HEAD'],
                                  capture_output=True, text=True)
        sha = full.stdout.strip()
        if sha != head:
            run(['git', '-C', str(src), 'checkout', '-q', sha])

    # UniXNU root image: no bootstrap root prefix. Paths like /var/db/idroid-auth and
    # /tmp/fairplayd.log are used as-is (they live on the writable Data volume).
    jb = src / 'src/jbroot.h'
    text = jb.read_text()
    old = '#define IDROID_ROOTLESS_ROOT "/var/jb"'
    if old in text:
        jb.write_text(text.replace(old, '#define IDROID_ROOTLESS_ROOT ""'))

    env = dict(os.environ)
    env.setdefault('IOS_MIN_VER', '')
    if not env['IOS_MIN_VER']:
        env.pop('IOS_MIN_VER')

    run(['sh', str(src / 'fetch_deps.sh')], cwd=src, env=env)
    run(['sh', str(src / 'build_deps.sh')], cwd=src, env=env)

    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
    sdk_ver = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-version'], text=True).strip()
    try:
        major = int(sdk_ver.split('.')[0])
    except ValueError:
        major = 27
    min_ver = '27.0' if major >= 27 else f'{major}.0'

    bin_out = Path(args.bin_out)
    bin_out.parent.mkdir(parents=True, exist_ok=True)
    run(['xcrun', '-sdk', 'iphoneos', 'clang++',
         '-target', f'arm64-apple-ios{min_ver}', '-isysroot', sdk,
         '-std=c++20', '-O2', '-fobjc-arc', '-Wall', '-Wextra',
         f'-DIDROID_PKG_VERSION="{IAUTH_VERSION}"',
         f'-I{src}/deps/iOSStore/app/src/main/cpp',
         '-framework', 'Foundation', '-lz', '-lpthread',
         str(src / 'src/idroid_fairplayd.mm'),
         str(src / 'build/deps/lib/libipa_fairplay_ios.a'),
         str(src / 'build/deps/lib/libipa_nac_ios.a'),
         '-o', str(bin_out)])
    run(['codesign', '--force', '--sign', '-', '--pagesize', '16384',
         '--identifier', 'org.unixnu.fairplayd', str(bin_out)])

    daemon_out = Path(args.daemon_out)
    daemon_out.mkdir(parents=True, exist_ok=True)
    (daemon_out / 'org.unixnu.fairplayd.plist').write_text(DAEMON_PLIST)
    print('built', bin_out)


if __name__ == '__main__':
    main()
