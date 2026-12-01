"""Whether a release contains an installed development build (mpdrussoundpi.common.sourcehistory)."""

import unittest

from mpdrussoundpi.common import sourcehistory

RELEASE, INSTALLED = "a" * 40, "b" * 40


class ContainsTests(unittest.TestCase):
    def test_the_compare_status_decides(self):
        asked = []
        for status, expected in (("ahead", True), ("identical", True), ("behind", False), ("diverged", False)):
            with self.subTest(status=status):
                def fetch(url, status=status):
                    asked.append(url)
                    return {"status": status}
                self.assertIs(sourcehistory.contains(RELEASE, INSTALLED, fetch=fetch), expected)
        self.assertEqual(asked[0], sourcehistory.API + f"/compare/{INSTALLED}...{RELEASE}")
        self.assertTrue(sourcehistory.API.startswith("https://api.github.com/repos/itcorner/MPDRussoundPi"))

    def test_equal_commits_need_no_request_and_bad_input_or_answers_conclude_nothing(self):
        self.assertTrue(sourcehistory.contains(RELEASE, RELEASE, fetch=lambda url: self.fail("no request")))
        for release, installed in (("abc", INSTALLED), (RELEASE, "B" * 40), (RELEASE, "")):
            with self.subTest(release=release, installed=installed), self.assertRaises(sourcehistory.HistoryError):
                sourcehistory.contains(release, installed, fetch=lambda url: {"status": "ahead"})
        for answer in ({}, {"status": "unknown"}):
            with self.subTest(answer=answer), self.assertRaises(sourcehistory.HistoryError):
                sourcehistory.contains(RELEASE, INSTALLED, fetch=lambda url, answer=answer: answer)


def commit(message):
    return {"sha": "c" * 40, "commit": {"message": message}}


class ChangesTests(unittest.TestCase):
    def test_merged_pull_requests_newest_first_without_release_merges(self):
        asked = []

        def fetch(url):
            asked.append(url)
            return {"total_commits": 6, "commits": [
                commit("Fix a typo"),
                commit("Merge pull request #10 from itcorner/feat/one\n\nAdd the first thing"),
                commit("Merge branch 'develop' into feat/two"),
                commit("Merge pull request #11 from itcorner/feat/two\n\n  Add the second thing  \n\nbody"),
                commit("Merge pull request #12 from itcorner/develop\n\nRelease 1.0.0"),
                commit("Merge pull request #13 from itcorner/fix/three"),
            ]}
        value = sourcehistory.changes(INSTALLED, RELEASE, fetch=fetch)
        self.assertEqual(value, {"more": 0, "entries": [{"number": 13, "title": ""},
                                                        {"number": 11, "title": "Add the second thing"},
                                                        {"number": 10, "title": "Add the first thing"}]})
        self.assertEqual(asked, [sourcehistory.API + f"/compare/{INSTALLED}...{RELEASE}?per_page=250"])

    def test_long_ranges_are_cut_and_marked(self):
        merges = [commit(f"Merge pull request #{n} from o/b{n}\n\nT{n}") for n in range(1, 41)]
        value = sourcehistory.changes(INSTALLED, RELEASE, fetch=lambda url: {"total_commits": 40, "commits": merges})
        self.assertEqual((len(value["entries"]), value["entries"][0]["number"], value["more"]), (30, 40, 10))
        partial = sourcehistory.changes(INSTALLED, RELEASE, fetch=lambda url: {"total_commits": 400, "commits": merges})
        self.assertEqual(partial["more"], -1, "GitHub listed only part of the range")

    def test_equal_commits_bad_input_and_bad_answers(self):
        self.assertEqual(sourcehistory.changes(RELEASE, RELEASE, fetch=lambda url: self.fail("no request")),
                         {"entries": [], "more": 0})
        with self.assertRaises(sourcehistory.HistoryError):
            sourcehistory.changes("abc", RELEASE, fetch=lambda url: {"commits": []})
        with self.assertRaises(sourcehistory.HistoryError):
            sourcehistory.changes(INSTALLED, RELEASE, fetch=lambda url: {"status": "ahead"})


if __name__ == "__main__":
    unittest.main()
