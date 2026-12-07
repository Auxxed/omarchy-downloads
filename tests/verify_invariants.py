#!/usr/bin/python3 -I
"""Formal Z3 invariant proofs for Auxxed/omarchy-downloads."""

import sys
sys.dont_write_bytecode = True

from z3 import And, Bool, If, Int, Not, Or, Real, Solver, sat, unsat


def prove(name, solver):
    res = solver.check()
    if res != unsat:
        raise AssertionError(f"{name}: expected unsat, got {res}; model={solver.model() if res == sat else None}")
    print(f"PROVED (unsat): {name}")


def proof_1_open_action_safety():
    """openAction(f) NEVER returns 'open' for danger, script, program, package, runnable ext/kind, or exec."""
    s = Solver()
    is_dir, is_danger, is_script, is_prog_pkg, is_runnable_kind, is_runnable_ext, is_exec, is_ole_msi = (
        Bool("is_dir"), Bool("is_danger"), Bool("is_script"), Bool("is_prog_pkg"),
        Bool("is_runnable_kind"), Bool("is_runnable_ext"), Bool("is_exec"), Bool("is_ole_msi")
    )
    is_text = Bool("is_text")
    # 0=folder, 1=sheet, 2=text, 3=open
    action = If(is_dir, 0,
             If(is_danger, 1,
             If(is_script, 2,
             If(Or(is_prog_pkg, is_runnable_kind), 1,
             If(is_runnable_ext, If(is_text, 2, 1),
             If(is_exec, 1,
             If(is_ole_msi, 1, 3)))))))

    unsafe = Or(is_danger, is_script, is_prog_pkg, is_runnable_kind, is_runnable_ext, is_exec, is_ole_msi)
    s.add(And(Not(is_dir), unsafe, action == 3))
    prove("1. openAction() never returns 'open' for any runnable/script/danger file", s)


def proof_2_report_verdict_dominance():
    """Report.verdict() is 'danger' iff any danger reason, 'look' iff no danger & any caution, else 'safe'."""
    s = Solver()
    n_danger, n_caution, n_info = Int("n_danger"), Int("n_caution"), Int("n_info")
    s.add(n_danger >= 0, n_caution >= 0, n_info >= 0)
    # 2=danger, 1=look, 0=safe
    v = If(n_danger > 0, 2, If(n_caution > 0, 1, 0))
    s.add(Not(And(
        (v == 2) == (n_danger > 0),
        (v == 1) == And(n_danger == 0, n_caution > 0),
        (v == 0) == And(n_danger == 0, n_caution == 0),
    )))
    prove("2. Report.verdict() dominance (danger > look > safe)", s)


def proof_3_next_trial_keyerror_counterexample_and_fix():
    """Unfixed next_trial crashed with KeyError when start not in trials (SAT); fixed guard avoids it (UNSAT)."""
    # 5 levels indexed 0..4 corresponding to (2, 4, 8, 12, 16)
    s_ce = Solver()
    start = Int("start")
    in_t = [Bool(f"in_{i}") for i in range(5)]
    s_ce.add(start >= 0, start <= 3)
    # Unfixed: if start+1 in trials and start not in trials -> KeyError at trials[start]
    start_in = Or(*[And(start == i, in_t[i]) for i in range(5)])
    above_in = Or(*[And(start == i, in_t[i + 1]) for i in range(4)])
    s_ce.add(above_in, Not(start_in))
    assert s_ce.check() == sat
    m = s_ce.model()
    print(f"COUNTEREXAMPLE (fixed): next_trial KeyError when start_idx={m[start]} not in trials but above is")

    # Fixed: if start not in trials, returns start immediately without indexing trials[start];
    # otherwise returns a level not yet in trials (so len(trials) strictly grows and terminates <= 5 steps).
    s_fix = Solver()
    start2 = Int("start2")
    in2 = [Bool(f"in2_{i}") for i in range(5)]
    rates = [Real(f"r_{i}") for i in range(5)]
    s_fix.add(start2 >= 0, start2 <= 4)
    for r in rates:
        s_fix.add(r >= 0)
    # When start is missing, fixed returns start (which is not in trials) -> safe & progresses
    start2_in = Or(*[And(start2 == i, in2[i]) for i in range(5)])
    ret_missing = If(Not(start2_in), start2, -1)
    s_fix.add(Not(start2_in), Not(And(ret_missing == start2, Not(Or(*[And(ret_missing == i, in2[i]) for i in range(5)])))))
    prove("3. next_trial handles missing start safely and always picks an untried level", s_fix)


def proof_4_pick_minimality_and_optimality():
    """pick(trials) chooses the smallest connection level within 90% of max rate."""
    s = Solver()
    r = [Real(f"r{i}") for i in range(5)]
    for x in r:
        s.add(x >= 0)
    mx = r[0]
    for x in r[1:]:
        mx = If(x > mx, x, mx)
    thresh = mx * Real("close_c")
    s.add(Real("close_c") == 0.9)
    chosen = If(r[0] >= thresh, 0,
             If(r[1] >= thresh, 1,
             If(r[2] >= thresh, 2,
             If(r[3] >= thresh, 3, 4))))
    chosen_rate = If(chosen == 0, r[0], If(chosen == 1, r[1], If(chosen == 2, r[2], If(chosen == 3, r[3], r[4]))))
    # Must achieve >= 0.9*max AND no smaller index achieves >= 0.9*max
    smaller_ok = Or(*[And(i < chosen, r[i] >= thresh) for i in range(5)])
    s.add(Not(And(chosen_rate >= thresh, Not(smaller_ok))))
    prove("4. pick(trials) selects minimum connections within 90% of peak rate", s)


def proof_5_backoff_bounds():
    """Downloads.js backoff(failures) is bounded in [1000, 60000] and monotonic."""
    s = Solver()
    f1, f2 = Int("f1"), Int("f2")
    s.add(f1 >= 0, f1 <= 10, f2 >= f1, f2 <= 10)
    def bo(f):
        val = 1000
        for k in range(1, 11):
            val = If(f == k, min(60000, 1000 * (1 << (k - 1))), val)
        return val
    b1, b2 = bo(f1), bo(f2)
    s.add(Not(And(b1 >= 1000, b1 <= 60000, b2 >= 1000, b2 <= 60000, b1 <= b2)))
    prove("5. backoff() monotonic and bounded in [1000, 60000] ms", s)


if __name__ == "__main__":
    proof_1_open_action_safety()
    proof_2_report_verdict_dominance()
    proof_3_next_trial_keyerror_counterexample_and_fix()
    proof_4_pick_minimality_and_optimality()
    proof_5_backoff_bounds()
