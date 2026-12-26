"""Guard SDK-scoped Swift conditions for iOS 27-only UI APIs."""
from pathlib import Path
import fnmatch
import unittest

PROJECT = Path(__file__).resolve().parents[1] / "src/ios/Minis.xcodeproj/project.pbxproj"
BASE = 'MINIS_FOLD_UI_CONDITION = "";'
FOLD = '"MINIS_FOLD_UI_CONDITION[sdk=iphone*27.*]" = MINIS_IOS27_1_UI;'
EXCLUDE_270 = '"MINIS_FOLD_UI_CONDITION[sdk=iphone*27.0*]" = "";'
SWIFT = '"SWIFT_ACTIVE_COMPILATION_CONDITIONS[sdk=iphone*27.*]" = "$(inherited) MINIS_IOS27_UI $(MINIS_FOLD_UI_CONDITION)";'

class SDKConditions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = PROJECT.read_text()

    def test_all_app_configurations_are_sdk_gated(self):
        for setting in (BASE, FOLD, EXCLUDE_270, SWIFT):
            self.assertEqual(self.text.count(setting), 3, setting)
        self.assertNotIn('MINIS_FOLD_UI_CONDITION = MINIS_IOS27_1_UI;', self.text)

    def test_sdk_matrix(self):
        cases = {
            'iphoneos26.5': (False, False),
            'iphonesimulator26.5': (False, False),
            'iphoneos27.0': (True, False),
            'iphonesimulator27.0': (True, False),
            'iphoneos27.1': (True, True),
            'iphonesimulator27.1': (True, True),
            'iphoneos27.2': (True, True),
        }
        for sdk, expected in cases.items():
            self.assertEqual(self.resolve(sdk), expected, sdk)

    @staticmethod
    def resolve(sdk):
        toolbar = fnmatch.fnmatchcase(sdk, 'iphone*27.*')
        matches = [(pattern, value) for pattern, value in (
            ('iphone*27.*', 'MINIS_IOS27_1_UI'),
            ('iphone*27.0*', ''),
        ) if fnmatch.fnmatchcase(sdk, pattern)]
        fold = max(matches, key=lambda pair: len(pair[0]))[1] if matches else ''
        return toolbar, fold == 'MINIS_IOS27_1_UI'

if __name__ == '__main__':
    unittest.main(verbosity=2)
