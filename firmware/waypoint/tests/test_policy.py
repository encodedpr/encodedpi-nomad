"""Offline policy checks; all router/network commands in recovery are stubs."""
import os
import pathlib
import subprocess
import tempfile
import unittest

POLICY = pathlib.Path(__file__).resolve().parents[1] / 'packages/waypoint-uplink-policy/files/usr/libexec'


class PolicyTests(unittest.TestCase):
    def test_cellular_recovery_respects_disabled_state_threshold_and_cooldown(self):
        source = (POLICY / 'babylon-cellular-watch').read_text()
        for name, auto, up, health, iterations, expected in [
            ('healthy', '1', 'true', 'online', 6, 0),
            ('administratively_disabled', '0', 'false', 'offline', 6, 0),
            ('short_failure', '1', 'false', 'offline', 2, 0),
            ('persistent_failure_and_cooldown', '1', 'false', 'offline', 20, 1),
        ]:
            with tempfile.TemporaryDirectory() as directory:
                root = pathlib.Path(directory)
                script = root/'watch'
                script.write_text(source.replace('/var/run/babylon', str(root/'run')))
                stub = root/'stub'
                stub.write_text('''#!/usr/bin/env python3
import os, pathlib, signal, sys
signal.signal(signal.SIGPIPE, signal.SIG_DFL)
root=pathlib.Path(os.environ['TEST_ROOT'])
command=pathlib.Path(sys.argv[0]).name
if command=='sleep':
    if sys.argv[1]=='60':
        p=root/'iterations'; n=int(p.read_text())+1 if p.exists() else 1; p.write_text(str(n))
        sys.exit(0 if n<=int(os.environ['ITERATIONS']) else 1)
elif command=='uci': print(os.environ['AUTO'])
elif command=='cut': print('10000')
elif command=='jsonfilter': print(os.environ['UP'])
elif command=='ubus': print('{}')
elif command=='cat':
    if sys.argv[1]=='/proc/uptime': print('10000.00 0.00')
    elif sys.argv[1].endswith('/STATUS'): print(os.environ['HEALTH'])
    else:
        try: print(pathlib.Path(sys.argv[1]).read_text().strip())
        except FileNotFoundError: sys.exit(1)
elif command in ('ifup','ifdown'):
    with (root/'actions').open('a') as f: f.write(command+' '+sys.argv[1]+'\\n')
        ''')
                stub.chmod(0o755)
                for cmd in ('sleep','uci','cut','jsonfilter','ubus','cat','logger','ifup','ifdown'):
                    (root/cmd).symlink_to(stub)
                environment = dict(os.environ, PATH=str(root)+':'+os.environ['PATH'], TEST_ROOT=str(root), AUTO=auto, UP=up, HEALTH=health, ITERATIONS=str(iterations))
                subprocess.run(['sh', str(script)], env=environment, check=True, timeout=15)
                actions=(root/'actions').read_text().splitlines() if (root/'actions').exists() else []
                self.assertEqual(actions, ['ifdown wwan','ifup wwan'] * expected, name)
                print('PASS '+name)

    def test_ipv6_ethernet_requires_both_health_checks_and_a_route(self):
        source = (POLICY / 'babylon-ipv6-preference').read_text()
        selector = source[source.index('select_uplink() {'):source.index('\napply_address()')]
        for v4, v6, wan, cell, expected in [
            ('online', 'online', '1', '1', 'ethernet'),
            ('offline', 'online', '1', '1', 'cellular'),
            ('online', 'offline', '1', '1', 'cellular'),
            ('online', 'online', '0', '1', 'cellular'),
            ('online', 'online', '0', '0', 'offline'),
            ('offline', 'offline', '1', '0', 'offline'),
        ]:
            with self.subTest(v4=v4, v6=v6, wan=wan, cell=cell):
                result = subprocess.check_output(
                    ['sh', '-c', selector + '\nselect_uplink "$@"',
                     'selector', v4, v6, wan, cell], text=True).strip()
                self.assertEqual(result, expected)
