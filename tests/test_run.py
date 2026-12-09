"""
run_module and cancel_job, in-process through an MCP client session against the fake GenePattern in
test_tools (its JSON follows b444; POST /v1/jobs takes {lsid, params: [{name, values}], tags}).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_tools  # noqa: E402  (as a module, so its tests aren't collected again here)
from test_tools import GP, LSID, PREPROCESS, TOKEN, FakeGP  # noqa: E402

from genepattern_mcp.settings import Settings  # noqa: E402
from genepattern_mcp.tools import jobs as jobs_module  # noqa: E402

GOOD = {"input.filename": "data/all_aml.gct", "pair": ["job:101/out.gct", "job:101/big.txt"]}


class RunTests(unittest.TestCase):
    call = test_tools.ToolTests.call

    def setUp(self):
        self.fake = FakeGP()
        jobs_module.POLL_SECONDS = 0.01

    def run_module(self, inputs, **kw):
        return self.call("run_module", {"name": "PreprocessDataset", "inputs": inputs, **kw})

    # ---- checks and what is sent

    def test_check_only_resolves_inputs_and_starts_nothing(self):
        r = self.run_module({**GOOD, "threshold.and.filter": "yes", "floor": 15,
                             "extra": ["job:101/out.gct", "https://data.example.org/b.res"]}, check_only=True)
        self.assertFalse(r["submitted"])
        self.assertIsNone(r["job_id"])
        self.assertEqual(r["inputs"]["input.filename"], [GP + "/users/alice/data/all_aml.gct"])
        self.assertEqual(r["inputs"]["pair"], [GP + "/jobResults/101/out.gct", GP + "/jobResults/101/big.txt"])
        self.assertEqual(r["inputs"]["extra"], [GP + "/jobResults/101/out.gct", "https://data.example.org/b.res"])
        self.assertEqual(r["inputs"]["threshold.and.filter"], ["1"])     # the label "yes" means the value "1"
        self.assertEqual(r["inputs"]["floor"], ["15"])
        self.assertIn("threshold.and.filter: used '1' for 'yes'.", r["warnings"])
        self.assertEqual(r["defaults"], {})                               # everything with a default was given
        self.assertEqual(self.fake.submitted, [])

    def test_defaults_are_reported_not_sent(self):
        r = self.run_module(GOOD, check_only=True)
        self.assertEqual(r["defaults"], {"threshold.and.filter": "1", "floor": "20"})
        self.assertNotIn("floor", r["inputs"])
        self.assertNotIn("job.memory", r["defaults"])   # job options: the server decides

    def test_run_submits_and_reports_the_job(self):
        r = self.run_module({**GOOD, "job.memory": "8 Gb"}, tags=["paper", " "])
        self.assertTrue(r["submitted"])
        self.assertEqual(r["job_id"], 500)
        self.assertEqual(r["status"], "running")
        self.assertEqual(r["web_link"], GP + "/pages/index.jsf?jobid=500")
        self.assertEqual(r["tags"], ["paper"])
        body = self.fake.submitted[0]
        self.assertEqual(body["lsid"], LSID)
        self.assertEqual(body["tags"], ["paper"])
        self.assertEqual({p["name"]: p["values"] for p in body["params"]},
                         {"input.filename": [GP + "/users/alice/data/all_aml.gct"],
                          "pair": [GP + "/jobResults/101/out.gct", GP + "/jobResults/101/big.txt"],
                          "job.memory": ["8 Gb"]})

    def test_refusals_are_all_reported_and_nothing_starts(self):
        text = self.run_module({"input.file": "x.gct", "threshold.and.filter": "maybe",
                                "pair": ["data/missing.gct"], "extra": ["job:abc"]})
        self.assertIn("Didn't start PreprocessDataset", text)
        self.assertIn("no parameter input.file. Did you mean input.filename?", text)
        self.assertIn("input.filename is required and has no default", text)
        self.assertIn("threshold.and.filter must be one of '0', '1'; got 'maybe'", text)
        self.assertIn("pair: data/missing.gct isn't in your Files tab", text)
        self.assertIn("job:<job id>/<file name>", text)
        self.assertEqual(self.fake.submitted, [])

    def test_one_value_parameters_and_missing_job_outputs(self):
        text = self.run_module({**GOOD, "input.filename": ["data/all_aml.gct", "data/all_aml.cls"]})
        self.assertIn("input.filename takes one value; got 2", text)
        text = self.run_module({**GOOD, "input.filename": "job:101/nope.gct"})
        self.assertIn("isn't in that job's outputs", text)

    def test_warnings_dont_stop_the_job(self):
        r = self.run_module({**GOOD, "input.filename": "https://data.example.org/data.txt", "floor": "abc",
                             "job.memory": "64 Gb", "job.queue": "long"})
        self.assertTrue(r["submitted"])
        w = " ".join(r["warnings"])
        self.assertIn("input.filename expects gct, res, dataset; data.txt", w)
        self.assertIn("floor should be a whole number", w)
        self.assertIn("job.memory: '64 Gb' isn't one of the server's usual values", w)
        self.assertFalse(any("data.example.org" in u for _, u, _ in self.fake.seen))   # external URLs aren't fetched

    def test_choice_case_and_compressed_files(self):
        r = self.run_module({**GOOD, "job.memory": "8 gb", "input.filename": "https://x.org/a.gct.gz"},
                            check_only=True)
        self.assertEqual(r["inputs"]["job.memory"], ["8 Gb"])
        self.assertFalse(any("input.filename expects" in w for w in r["warnings"]))

    def test_license_and_missing_pipeline_steps(self):
        self.assertIn("license that must be accepted first", self.call("run_module", {"name": "Licensed", "inputs": {}}))
        self.assertIn("pipeline steps aren't installed: Gone",
                      self.call("run_module", {"name": "Preprocess.Pipeline", "inputs": {}}))
        self.assertIn("Did you mean PreprocessDataset",
                      self.call("run_module", {"name": "PreprocesDataset", "inputs": {}}))

    def test_genepattern_refusing_the_job(self):
        self.fake.submit_refusal = "Max simultaneous jobs exceeded."
        text = self.run_module(GOOD)
        self.assertIn("GenePattern didn't start the job: Max simultaneous jobs exceeded.", text)
        self.assertIn("whoami", text)

    def test_wait_for_the_new_job(self):
        self.fake.finish_after = 2
        self.fake.running.add(500)
        orig = self.fake._job

        def finishing(j):
            j = orig(j)
            if int(j["jobId"]) == 500 and self.fake.status_calls >= 2:
                j["status"].update(isFinished=True, hasError=False)
            return j
        self.fake._job = finishing
        r = self.run_module(GOOD, wait_seconds=10)
        self.assertEqual(r["status"], "finished")

    def test_text_is_sent_as_given_but_references_are_tidied(self):
        r = self.run_module({**GOOD, "input.filename": "  data/all_aml.gct ", "threshold.and.filter": " yes ",
                             "job.queue": "  my queue "}, check_only=True)
        self.assertEqual(r["inputs"]["job.queue"], ["  my queue "])      # text keeps its spaces
        self.assertEqual(r["inputs"]["input.filename"], [GP + "/users/alice/data/all_aml.gct"])
        self.assertEqual(r["inputs"]["threshold.and.filter"], ["1"])

    def test_listed_files_on_this_server_must_still_be_there(self):
        annotation = next(e["annotation"] for e in PREPROCESS["params"] if "annotation" in e)
        choices = annotation["choiceInfo"]["choices"]
        saved = list(choices)
        self.addCleanup(lambda: choices.__setitem__(slice(None), saved))
        here, gone = GP + "/users/alice/data/all_aml.gct", GP + "/users/shared/gtf/old.gtf"
        choices += [{"value": here, "label": "here"}, {"value": gone, "label": "gone"}]
        r = self.run_module({**GOOD, "annotation": here}, check_only=True)
        self.assertEqual(r["inputs"]["annotation"], [here])
        text = self.run_module({**GOOD, "annotation": gone}, check_only=True)
        self.assertIn(f"annotation: the listed file {gone} is no longer on the server", text)
        r = self.run_module({**GOOD, "annotation": "https://data.example.org/gtf/g3.gtf"}, check_only=True)
        self.assertEqual(r["inputs"]["annotation"], ["https://data.example.org/gtf/g3.gtf"])   # not fetched
        self.assertFalse(any("data.example.org" in u for _, u, _ in self.fake.seen))

    def test_no_answer_to_the_submission_says_to_check_before_retrying(self):
        self.fake.submit_timeout = True
        text = self.run_module(GOOD)
        self.assertIn("may or may not have started", text)
        self.assertIn("Check list_jobs", text)
        self.assertNotIn("Try again", text)
        self.assertEqual(len(self.fake.submitted), 1)      # sent once, not retried

    def test_a_failing_status_check_keeps_the_job_id(self):
        self.fake.status_error = True
        r = self.run_module(GOOD, wait_seconds=5)
        self.assertEqual((r["submitted"], r["job_id"], r["status"]), (True, 500, None))
        self.assertTrue(any("couldn't read the job's status" in w and "get_job 500" in w for w in r["warnings"]))

    def test_read_only_mode_has_no_run_or_cancel(self):
        text = self.call("run_module", {"name": "PreprocessDataset", "inputs": {}},
                         settings=Settings(genepattern_url=GP, token=TOKEN, read_only=True))
        self.assertIn("Unknown tool", text)

    # ---- cancel_job

    def test_cancel_a_running_job(self):
        r = self.call("cancel_job", {"job_id": 103})
        self.assertEqual((r["cancelled"], r["status"]), (True, "running"))
        self.assertEqual(self.fake.terminated, [103])
        self.assertIn("Terminated Job: 103", r["message"])

    def test_cancel_leaves_finished_jobs_alone(self):
        r = self.call("cancel_job", {"job_id": 101})
        self.assertEqual((r["cancelled"], r["status"]), (False, "finished"))
        self.assertEqual(self.fake.terminated, [])
        self.assertIn("no job 999", self.call("cancel_job", {"job_id": 999}))


if __name__ == "__main__":
    unittest.main()
