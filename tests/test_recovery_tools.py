from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from cryptography.fernet import Fernet
from ops import recovery_tools as r

class RecoveryToolsTest(TestCase):
    def test_authenticated_backup_and_wrong_key(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'input';source.write_bytes(b'synthetic dump');out=root/'encrypted'
            key=Fernet.generate_key().decode();r.encrypted_write(source,out,key)
            self.assertNotIn(b'synthetic dump',out.read_bytes())
            r.decrypt_archive(out,root/'restored',key);self.assertEqual((root/'restored').read_bytes(),source.read_bytes())
            with self.assertRaises(ValueError):r.decrypt_archive(out,root/'wrong',Fernet.generate_key().decode())
            with self.assertRaises(FileExistsError):r.encrypted_write(source,out,key)
            self.assertFalse((root/'wrong').exists())
    def test_refuse_source_or_nonempty_target(self):
        src='postgresql://test:test@source.invalid/school?sslmode=require'
        with self.assertRaises(ValueError):r.drill(Path('backup'),src,src,Fernet.generate_key().decode())
        with self.assertRaises(ValueError):r.drill(Path('backup'),src,'postgresql://test:test@recovery.invalid/main?sslmode=require',Fernet.generate_key().decode())
        with TemporaryDirectory() as tmp, mock.patch.object(r,'run',return_value='1') as run:
            with self.assertRaises(ValueError):r.drill(Path(tmp)/'backup',src,'postgresql://test:test@recovery.invalid/ageb_recovery_demo?sslmode=require',Fernet.generate_key().decode())
            self.assertEqual(run.call_count,1)
    def test_private_destination_guard(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp);(folder/'.git').mkdir()
            with self.assertRaises(ValueError):r.check_private_path(folder/'backup')
        with self.assertRaises(ValueError):r.connection_env('postgresql://u:p@my-pooler.invalid/db')
        with self.assertRaises(ValueError):r.connection_env('postgresql://u:p@my.invalid/db?sslmode=disable')
