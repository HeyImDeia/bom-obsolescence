"""The drift experiment's spread calculation and its run loop, with a fake model."""
import unittest

from scripts.lifecycle.nimble_drift import FakeCachedNimble, body_arguments, render, run, spread, stable_setting


def row(setting, notice, order, choice, **probabilities):
    return {"setting": setting, "notice": notice, "order": order, "choice": choice, "probabilities": probabilities}


class SpreadTests(unittest.TestCase):
    def test_flips_and_largest_difference_per_notice_and_setting(self):
        report = spread([
            row("default", "A", "fixed", "end_of_life", end_of_life=0.52, routine_change=0.48),
            row("default", "A", "shuffled", "routine_change", end_of_life=0.47, routine_change=0.53),
            row("default", "A", "fixed", "end_of_life", end_of_life=0.51, routine_change=0.49),
            row("default", "B", "fixed", "routine_change", routine_change=0.9, unclear=0.1),
            row("default", "B", "shuffled", "routine_change", routine_change=0.88, unclear=0.12),
            row("off", "A", "fixed", "end_of_life", end_of_life=0.52, routine_change=0.48),
            row("off", "A", "shuffled", "end_of_life", end_of_life=0.52, routine_change=0.48),
            {"setting": "off", "notice": "B", "order": "fixed", "error": "model_timeout"},
        ])
        default = report["default"]
        self.assertEqual(default["notices"]["A"], {
            "answers": 3, "choices": ["end_of_life", "routine_change"], "largest_difference": 0.05,
            "largest_difference_fixed_order": 0.01})
        self.assertEqual(default["notices"]["B"]["choices"], ["routine_change"])
        self.assertEqual(default["notices"]["B"]["largest_difference"], 0.02)
        self.assertEqual((default["flips"], default["largest_difference"], default["errors"]), (1, 0.05, 0))
        self.assertEqual(default["largest_difference_fixed_order"], 0.01)
        self.assertEqual((report["off"]["flips"], report["off"]["largest_difference"], report["off"]["errors"]),
                         (0, 0.0, 1))

    def test_a_category_missing_from_one_answer_counts_as_zero(self):
        report = spread([row("s", "A", "fixed", "unclear", unclear=0.6),
                         row("s", "A", "fixed", "unclear", unclear=0.6, end_of_life=0.3)])
        self.assertEqual(report["s"]["largest_difference"], 0.3)

    def test_the_stable_setting_has_no_errors_fewest_flips_then_least_spread(self):
        steady = [row("steady", "A", "fixed", "x", x=0.7), row("steady", "A", "shuffled", "x", x=0.7)]
        moving = [row("moving", "A", "fixed", "x", x=0.7), row("moving", "A", "shuffled", "x", x=0.6)]
        failed = [row("failed", "A", "fixed", "x", x=0.7), {"setting": "failed", "notice": "A", "error": "e"}]
        self.assertEqual(stable_setting(spread(moving + steady + failed)), "steady")
        self.assertEqual(stable_setting(spread(moving + failed)), "moving")
        self.assertEqual(stable_setting(spread(steady[:1] + [row("same", "A", "fixed", "x", x=0.7)])), "steady")
        self.assertIsNone(stable_setting(spread(failed[1:])))

    def test_benchmark_arguments_for_a_setting(self):
        self.assertEqual(body_arguments({}), "(no --nimble-body)")
        self.assertEqual(body_arguments({"options": {"cache_prompt": False}, "cache_prompt": False}),
                         "--nimble-body 'options={\"cache_prompt\":false}' --nimble-body 'cache_prompt=false'")


class RunTests(unittest.TestCase):
    STATES = {f"N{i}": {"title": f"Notice {i}", "text": f"Text of notice {i}, discontinued." * (i + 1)} for i in range(4)}
    SETTINGS = {"default": {}, "off": {"cache_prompt": False}}

    def test_every_notice_in_every_pass_fixed_and_shuffled_per_setting(self):
        sent = []

        def ask(state, questions, body):
            sent.append((state["title"], body))
            return FakeCachedNimble()(state, questions, body)

        answers = run(ask, self.STATES, self.SETTINGS, seed=1)
        self.assertEqual(len(answers), 2 * 4 * 4)
        self.assertEqual([body for _, body in sent], [{}] * 16 + [{"cache_prompt": False}] * 16)
        titles = [title for title, _ in sent]
        fixed = [f"Notice {i}" for i in range(4)]
        self.assertEqual((titles[0:4], titles[8:12]), (fixed, fixed))
        self.assertEqual(sorted(titles[4:8]), fixed)
        self.assertNotEqual(titles[4:8], fixed)
        self.assertNotEqual(titles[4:8], titles[12:16])
        self.assertEqual(titles[:16], titles[16:])  # The same orders under every setting.
        self.assertEqual(list(sent[0][1]), [])

    def test_an_order_dependent_model_drifts_until_the_cache_is_off(self):
        model = FakeCachedNimble()
        report = spread(run(model, self.STATES, self.SETTINGS, seed=1))
        self.assertGreater(report["default"]["largest_difference"], 0)
        self.assertEqual(report["off"]["largest_difference"], 0)
        self.assertEqual(stable_setting(report), "off")
        self.assertIn("Stable setting: off. Benchmark argument: --nimble-body 'cache_prompt=false'",
                      render(report, self.SETTINGS))

    def test_a_failed_request_is_a_row_with_its_error(self):
        from bom_scaffold.clients.model_client import ModelClientError

        def ask(state, questions, body):
            raise ModelClientError("model_timeout", "safe")

        answers = run(ask, self.STATES, {"default": {}}, orders=["fixed"])
        self.assertEqual({a["error"] for a in answers}, {"model_timeout"})
        self.assertEqual(spread(answers)["default"]["errors"], 4)


if __name__ == "__main__":
    unittest.main()
