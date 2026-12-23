#!/usr/bin/env python3
"""Observer protocol tests only; no iSH/CI/target program is executed."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
S=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('uname_bounds',S/'test_r73_uname_bounds.py')
u=importlib.util.module_from_spec(spec);spec.loader.exec_module(u)

def result(rc=42,out='OLD_COPY_OVERFLOW_REJECTED len=65 cap=65 calls=1\n',err=''):
 return SimpleNamespace(returncode=rc,stdout=out,stderr=err)
class ObserverTests(unittest.TestCase):
 def test_exact_rejection(self):u.check_observer_result(result(),65)
 def test_exact_inbounds(self):
  for n in (0,1,32,63,64):u.check_observer_result(result(0,'OLD_COPY_IN_BOUNDS\n'),n)
 def test_signal_never_passes(self):
  for rc in (-5,-6,-11,133,134,139):
   with self.subTest(rc=rc),self.assertRaises(RuntimeError):u.check_observer_result(result(rc),65)
 def test_success_code_with_rejection_text_fails(self):
  with self.assertRaises(RuntimeError):u.check_observer_result(result(0),65)
 def test_wrong_length_capacity_calls_and_noise_fail(self):
  for out in ('OLD_COPY_OVERFLOW_REJECTED len=66 cap=65 calls=1\n','OLD_COPY_OVERFLOW_REJECTED len=65 cap=66 calls=1\n','OLD_COPY_OVERFLOW_REJECTED len=65 cap=65 calls=0\n','OLD_COPY_OVERFLOW_REJECTED\n','noise\n'+result().stdout,result().stdout+'extra\n'):
   with self.subTest(out=out),self.assertRaises(RuntimeError):u.check_observer_result(result(out=out),65)
 def test_stderr_fails(self):
  with self.assertRaises(RuntimeError):u.check_observer_result(result(err='HOST CRASH'),65)
 def test_inbounds_must_not_claim_overflow(self):
  with self.assertRaises(RuntimeError):u.check_observer_result(result(),64)
 def test_fixed_production_source_is_not_instrumented(self):
  text=(S/'test_r73_uname_bounds.py').read_text()
  self.assertIn('body=extract(text);',text)
  self.assertIn('observed=original.replace(OLD,',text)
  self.assertIn("require(observed!=original and observed.count('observe_hostname_copy(')==1",text)
  self.assertNotIn('-U_FORTIFY_SOURCE',text)
  self.assertNotIn('-D_FORTIFY_SOURCE=0',text)
if __name__=='__main__':unittest.main(verbosity=2)
