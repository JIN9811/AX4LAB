#!/usr/bin/env python3
"""Qt recorder/OpenSSL reader parity without ROS or hardware. Run in build image."""
import hashlib
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
PACKAGES = ('rebot_bt_console', 'rebot_rviz_controls')
SEED = "<robot><joint><limit upper='1'/></joint><ros2_control name='robot' type='system'><joint name='left_joint1'><state_interface name='position'><param name='initial_value'>VALUE</param></state_interface></joint></ros2_control></robot>"

class ModelFingerprintParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='fingerprint-parity-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.programs = []
        for package in PACKAGES:
            source = Path(cls.tmp.name) / (package + '.cpp')
            includes = f'#include "{package}/model_fingerprint.hpp"\n'
            body = 'std::string bytes((std::istreambuf_iterator<char>(std::cin)),{});auto split=bytes.find(char(0));auto stable=rebot_model_fingerprint::stable_urdf(bytes.substr(0,split))+bytes.substr(split);'
            if package == PACKAGES[0]:
                includes += '#include <openssl/sha.h>\n#include <iomanip>\n'
                body += 'unsigned char digest[SHA256_DIGEST_LENGTH];SHA256(reinterpret_cast<const unsigned char*>(stable.data()),stable.size(),digest);for(auto b:digest)std::cout<<std::hex<<std::setfill(\'0\')<<std::setw(2)<<static_cast<unsigned>(b);'
                libs = ['-lcrypto']
            else:
                includes += '#include <QCryptographicHash>\n'
                body += 'std::cout<<QCryptographicHash::hash(QByteArray::fromStdString(stable),QCryptographicHash::Sha256).toHex().toStdString();'
                libs = shlex.split(subprocess.check_output(['pkg-config', '--cflags', '--libs', 'Qt5Core'], text=True))
            source.write_text(includes + '#include <iostream>\nint main(){' + body + '}\n')
            executable = source.with_suffix('')
            subprocess.run(['c++', '-std=c++17', '-fPIC', '-I', str(ROOT/'src'/package/'include'), str(source), '-o', str(executable), *libs], check=True)
            cls.programs.append(executable)

    def hashes(self, urdf, srdf='semantic'):
        values = [subprocess.check_output([str(p)], input=(urdf+'\0'+srdf).encode()).decode() for p in self.programs]
        self.assertEqual(values[0], values[1], 'Recorder and reader diverged')
        return values[0]

    def test_helpers_remain_identical(self):
        headers = [(ROOT/'src'/p/'include'/p/'model_fingerprint.hpp').read_bytes() for p in PACKAGES]
        self.assertEqual(*headers)

    def test_startup_seeds_do_not_change_model_identity(self):
        expected = hashlib.sha256((SEED.replace('VALUE', '')+'\0semantic').encode()).hexdigest()
        for seed in ('0.1', '-2.3456789', '  12.0\n', ''):
            with self.subTest(seed=seed):self.assertEqual(self.hashes(SEED.replace('VALUE', seed)), expected)
        double = SEED.replace("'", '"').replace('VALUE', '-0.42')
        self.assertEqual(self.hashes(double), hashlib.sha256((double.replace('-0.42','')+'\0semantic').encode()).hexdigest())

    def test_geometry_limits_semantics_and_unrelated_parameters_remain_strict(self):
        original = self.hashes(SEED)
        self.assertNotEqual(original, self.hashes(SEED.replace("upper='1'", "upper='2'")))
        self.assertNotEqual(original, self.hashes(SEED.replace('<joint>', '<joint><origin xyz="1 0 0"/>')))
        self.assertNotEqual(original, self.hashes(SEED, 'changed semantic'))
        for xml in ("<robot><param name='initial_value'>VALUE</param></robot>",
                    "<robot><ros2_control><param name='initial_value'>VALUE</param></ros2_control></robot>",
                    "<robot><state_interface><param name='initial_value'>VALUE</param></state_interface></robot>",
                    '<robot><!--'+SEED+'--></robot>',
                    '<robot><![CDATA['+SEED+']]></robot>'):
            with self.subTest(xml=xml):self.assertNotEqual(self.hashes(xml), self.hashes(xml.replace('VALUE','other')))

if __name__ == '__main__':unittest.main(verbosity=2)
