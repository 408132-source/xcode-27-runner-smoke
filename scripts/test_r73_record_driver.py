import importlib.util,json,pathlib,unittest,tempfile,hashlib,subprocess,sys,ast,os
S=pathlib.Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('r73driver',S/'r73_record_driver.py');d=importlib.util.module_from_spec(spec);spec.loader.exec_module(d)
class DriverTests(unittest.TestCase):
 def test_25_unique_inputs(self):
  self.assertEqual(len(d.CONFIG['images']),25);self.assertEqual(len({r['filename'] for r in d.CONFIG['images']}),25)
 def test_78_signed_locked_packages(self):
  self.assertEqual(len(d.LOCK['packages']),78)
  for p in d.LOCK['packages']:
   self.assertRegex(p['sha256'],r'^[a-f0-9]{64}$');self.assertTrue(p['url'].startswith('https://dl-cdn.alpinelinux.org/alpine/'))
 def test_all_targets_in_package_lock(self):
  by={p['name']:p for p in d.LOCK['packages']}
  for row in d.CONFIG['images']:
   if row['package'] not in ('busybox','zlib'):
    self.assertEqual(by[row['package']]['version'],row['version'])
 def test_every_row_has_correctness_fixture(self):
  for row in d.CONFIG['images']:
   argv,marker=d.fixture(row);self.assertTrue(argv);self.assertIn(marker,('shell','python','node','imaging','numpy','sqlite','tls','pcre','ssh'))
 def test_zlib_fixture_really_calls_shared_libz(self):
  row=next(r for r in d.CONFIG['images'] if r['name']=='zlib')
  argv,marker=d.fixture(row)
  self.assertEqual(argv,['/usr/bin/python3','/tmp/r73/python_stdlib.py']);self.assertEqual(marker,'python')
  self.assertIn('zlib.compress', (S/'aot_fixtures/python_stdlib.py').read_text())
 def test_python_fixtures_use_absolute_commands_not_host_path_resolution(self):
  python_rows=0
  for row in d.CONFIG['images']:
   argv,_=d.fixture(row)
   if argv and 'python' in argv[0]:
    self.assertEqual(argv[0],'/usr/bin/python3',row['name']);python_rows+=1
  self.assertEqual(python_rows,19)
 def test_python_fixture_guard_kills_previous_bare_path_route(self):
  from unittest.mock import patch
  real=d.fixture
  def old_route(row):
   argv,marker=real(row)
   if argv and argv[0]=='/usr/bin/python3':argv=['python3']+argv[1:]
   return argv,marker
  with patch.object(d,'fixture',side_effect=old_route):
   with self.assertRaisesRegex(AssertionError,'/usr/bin/python3'):self.test_python_fixtures_use_absolute_commands_not_host_path_resolution()
 def test_sshd_uses_an_isolated_config_and_one_subsystem(self):
  from unittest.mock import patch,MagicMock
  with tempfile.TemporaryDirectory() as td:
   root=pathlib.Path(td);log=root/'ready';log.write_text('R73_READY')
   process=MagicMock();process.poll.return_value=None
   with patch.object(d,'WORK',root),patch.object(d,'guest',return_value=log),patch.object(d.subprocess,'Popen',return_value=process) as spawn:
    p,stream=d.start_server();stream.close();argv=spawn.call_args.args[0]
   sshd=argv.index('/usr/sbin/sshd');self.assertEqual(argv[sshd+1:sshd+3],['-f','/dev/null'])
   self.assertEqual(argv.count('Subsystem=sftp /usr/lib/ssh/sftp-server'),1)
 def test_bundle_reuses_verified_cached_base(self):
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as td:
   root=pathlib.Path(td);up=root/'up';work=root/'work';work.mkdir()
   payload=b'controlled-base-fixture';(work/'base.tar.gz').write_bytes(payload)
   config={'base_archive':{'sha256':hashlib.sha256(payload).hexdigest()}}
   with patch.object(d,'UP',up),patch.object(d,'WORK',work),patch.object(d,'CONFIG',config),patch.object(d,'run',side_effect=StopIteration):
    with self.assertRaises(StopIteration):d.bundle_root()
   self.assertEqual((up/'deps/.cache/alpine-minirootfs-3.21.0-aarch64.tar.gz').read_bytes(),payload)
 def test_fixture_missing_marker_fails(self):
  with tempfile.TemporaryDirectory() as td:
   p=pathlib.Path(td)/'log';p.write_text('all good\n')
   with self.assertRaises(RuntimeError):d.check_fixture(p,'python')
 def test_fixture_error_and_success_both_fails(self):
  with tempfile.TemporaryDirectory() as td:
   p=pathlib.Path(td)/'log';p.write_text('Traceback\nR73_FIXTURE_OK python\n')
   with self.assertRaises(RuntimeError):d.check_fixture(p,'python')
 def test_fixture_success(self):
  with tempfile.TemporaryDirectory() as td:
   p=pathlib.Path(td)/'log';p.write_text('R73_FIXTURE_OK python 100\n');d.check_fixture(p,'python')
 def test_staging_rejects_parent_path(self):
  with tempfile.TemporaryDirectory() as td:
   p=pathlib.Path(td)/'data';p.write_text('fixture')
   with self.assertRaises(RuntimeError):d.tar_stage([(p,'../oops')],pathlib.Path(td)/'test.tar')
 def test_catalog_updates_exact_rows(self):
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as td:
   root=pathlib.Path(td);p=root/'src/ios/Agent/ISH/AOJITCatalog.swift';p.parent.mkdir(parents=True)
   text='\n'.join('file: "'+r['old_filename']+'", buildId: "'+r['old_build_id']+'", package: "'+r['old_package']+'"' for r in d.CONFIG['images'])
   p.write_text(text);config=dict(d.CONFIG);config['catalog_sha256']=hashlib.sha256(text.encode()).hexdigest()
   with patch.object(d,'UP',root),patch.object(d,'EVIDENCE',root),patch.object(d,'CONFIG',config):d.update_catalog()
   actual=p.read_text()
   for r in d.CONFIG['images']:self.assertIn('file: "'+r['filename']+'", buildId: "'+r['build_id']+'", package: "'+r['package']+' '+r['version']+'"',actual)
 def test_driver_has_no_network_package_update(self):
  source=(S/'r73_record_driver.py').read_text()
  self.assertNotIn('apk upgrade',source);self.assertNotIn('pip install',source);self.assertNotIn('npm i ',source)
  self.assertIn('apk add --no-network',source);self.assertNotIn("'-r',",source);self.assertNotIn('record_images.sh',source)
 def test_workflow_only_one_record_and_no_second_root_reset(self):
  source=(S.parent/'.github/workflows/minis-ios.yml').read_text()
  self.assertEqual(source.count('r73_record_driver.py --phase record'),1)
  self.assertEqual(source.count('r73_record_driver.py --phase abi'),1)
  self.assertNotIn('bash deps/prepare_alpine_rootfs.sh',source)
  self.assertIn('r73_aot_verify.py verify-app',source);self.assertIn('if: always()',source)
 def test_private_material_not_in_artifact_root(self):
  source=(S/'r73_record_driver.py').read_text()
  self.assertIn("server_log=WORK/",source);self.assertIn("cert=WORK/",source)
  self.assertIn("arcname='manifest.json'",source)
 def test_preflight_eof_regression_positive(self):
  with tempfile.TemporaryDirectory() as td:
   r=pathlib.Path(td);a=r/'aot';a.mkdir();m={}
   for x in d.CONFIG['images']:
    b=b'ish_aot fixture (inventory only)\n';(a/x['filename']).write_bytes(b);m[x['filename']]={'sha256':hashlib.sha256(b).hexdigest(),'build_id':x['build_id'],'package':x['package']+' '+x['version']}
   catalog='static let catalog: [AOJITImage] = [\n'+''.join('build: AOJITBuild(file: "'+x['filename']+'", buildId: "'+x['build_id']+'", package: "'+x['package']+' '+x['version']+'")\n' for x in d.CONFIG['images'])+'\n    ]'
   c=r/'catalog';c.write_text(catalog);mf=r/'manifest';mf.write_text(json.dumps(m));report=r/'report'
   args=[sys.executable,str(S/'r73-aot-preflight.py'),'--catalog',str(c),'--aot-dir',str(a),'--manifest',str(mf),'--manifest-sha256',hashlib.sha256(mf.read_bytes()).hexdigest(),'--report',str(report)]
   p=subprocess.run(args,capture_output=True,text=True,timeout=30);self.assertEqual(p.returncode,0,p.stderr+p.stdout)
   (a/d.CONFIG['images'][0]['filename']).write_text('changed')
   p=subprocess.run(args,capture_output=True,text=True,timeout=30);self.assertEqual(p.returncode,2)
 def test_uname_patch_receipt_and_repeat_refusal(self):
  from unittest.mock import patch
  before=b'void fixture(void) {\n    strcpy(uts->hostname, hostname);\n}\n'
  after=before.replace(b'strcpy(uts->hostname, hostname);',b'snprintf(uts->hostname, sizeof(uts->hostname), "%s", hostname);')
  # Synthetic hashes test the guard mechanics; separate exact-source C tests use production pins.
  with tempfile.TemporaryDirectory() as td:
   root=pathlib.Path(td);source=root/'ish';(source/'kernel').mkdir(parents=True);evidence=root/'evidence';evidence.mkdir()
   p=source/'kernel/uname.c';p.write_bytes(before)
   with patch.object(d,'ISH_SOURCE',source),patch.object(d,'EVIDENCE',evidence),patch.object(d,'UNAME_BEFORE',hashlib.sha256(before).hexdigest()),patch.object(d,'UNAME_AFTER',hashlib.sha256(after).hexdigest()):
    receipt=d.patch_uname_source();self.assertEqual(p.read_bytes(),after)
    self.assertEqual(json.loads((evidence/'uname-source-fix.json').read_text()),receipt)
    with self.assertRaisesRegex(RuntimeError,'uname source hash mismatch'):d.patch_uname_source()
    self.assertEqual(p.read_bytes(),after)
 def test_uname_source_drift_rejected_before_write(self):
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as td:
   root=pathlib.Path(td);source=root/'ish';(source/'kernel').mkdir(parents=True);p=source/'kernel/uname.c';p.write_bytes(b'drift')
   with patch.object(d,'ISH_SOURCE',source),patch.object(d,'EVIDENCE',root):
    with self.assertRaisesRegex(RuntimeError,'uname source hash mismatch'):d.patch_uname_source()
   self.assertEqual(p.read_bytes(),b'drift');self.assertFalse((root/'uname-source-fix.json').exists())
 def test_uname_patch_before_compile_or_guest(self):
  tree=ast.parse((S/'r73_record_driver.py').read_text());prepare=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=='prepare')
  calls=[x for x in prepare.body if isinstance(x,ast.Expr) and isinstance(x.value,ast.Call)]
  patch_pos=next(i for i,x in enumerate(calls) if isinstance(x.value.func,ast.Name) and x.value.func.id=='patch_uname_source')
  run_pos=next(i for i,x in enumerate(calls) if isinstance(x.value.func,ast.Name) and x.value.func.id=='run')
  self.assertLess(patch_pos,run_pos)
  regression=calls[run_pos].value
  self.assertEqual(regression.args[1].value,'uname-bounds-regression')
  self.assertIn('test_r73_uname_bounds.py',ast.unparse(regression))
if __name__=='__main__':unittest.main(verbosity=2)
