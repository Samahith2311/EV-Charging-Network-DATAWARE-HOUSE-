"""
Live simulation: insert realistic new sessions every few seconds through
services.session_service.insert_session, so cost, time_key and the fault rule all fire.
Open the dashboard page "Live Monitor" to watch it.

    python scripts/simulate_live.py --rate 0.5 --duration 60
    python scripts/simulate_live.py --rate 1 --duration 0        # run until Ctrl+C
    python scripts/simulate_live.py --cleanup                    # remove everything it created

--rate         sessions per second (0.5 = one every 2 s)
--duration     seconds to run; 0 = until Ctrl+C
--burst-prob   chance per step of a failure burst (3 failures) on a problem connector
--repair-after seconds before a simulated crew resolves an open fault
"""
import os, sys, time, random, argparse
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pymongo import MongoClient
from dotenv import load_dotenv
from services import live_sim

load_dotenv()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rate", type=float, default=0.5)
    ap.add_argument("--duration", type=float, default=60)
    ap.add_argument("--burst-prob", type=float, default=0.03)
    ap.add_argument("--repair-after", type=float, default=60)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--cleanup", action="store_true")
    a = ap.parse_args()
    if a.rate <= 0:
        sys.exit("--rate must be > 0")
    db = MongoClient(os.getenv("MONGO_URI", "mongodb://localhost:27017"))[os.getenv("DB_NAME", "ev_charging_dw")]
    if a.cleanup:
        return print(f"removed {live_sim.cleanup(db)} simulated sessions and restored affected stations")

    rng, ctx = random.Random(a.seed), live_sim.load_context(db)
    if not ctx["conns"]:
        sys.exit("no synthetic stations found; run data_generator.generate_sessions first")
    print(f"simulating at {a.rate}/s for {'ever' if a.duration == 0 else f'{a.duration:.0f}s'} "
          f"({len(ctx['problem'])} problem connectors); Ctrl+C to stop")
    sessions = faults = repaired = 0
    start = time.monotonic()
    try:
        while a.duration == 0 or time.monotonic() - start < a.duration:
            r = live_sim.tick(db, ctx, rng, a.burst_prob)
            sessions += r["sessions"]; faults += len(r["faults"])
            repaired += live_sim.repair_old_faults(db, a.repair_after)
            for f in r["faults"]:
                print(f"  ! fault raised {f}")
            print(f"  +{r['sessions']} session(s)  total {sessions}  faults {faults}", end="\r", flush=True)
            time.sleep(1 / a.rate)
    except KeyboardInterrupt:
        print("\nstopped by Ctrl+C")
    stats = live_sim.live_stats(db)
    print(f"\ninserted {sessions} sessions, {faults} faults raised, {repaired} repaired | now: {stats}")
    print("run with --cleanup to remove the simulated data")


if __name__ == "__main__":
    main()
