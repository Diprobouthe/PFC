import unittest

from community.review_calibration import profiles
from community.review_evaluation import Review


class ReviewerCalibrationTests(unittest.TestCase):
    def test_minority_is_not_penalized(self):
        rows = [Review(str(i), "b", {"a": "yes"}, 5, True) for i in range(4)]
        rows.append(Review("minority", "b", {"a": "no"}, 1, True))
        p = profiles(rows, {"b": {"a": 1}})
        self.assertEqual(p["minority"].peer_bias, -4)
        self.assertEqual(p["minority"].information_prior, 1)
        self.assertEqual(p["0"].peer_bias, 1)

    def test_missing_and_internal_bias(self):
        rows = [Review("u", "b", {"a": "yes", "b": "unknown"}, 1, True)]
        p = profiles(rows, {"b": {"a": 1, "b": 1}})["u"]
        self.assertEqual(p.coverage, .5)
        self.assertEqual(p.internal_bias, -2)
        self.assertIsNone(p.peer_bias)
        self.assertAlmostEqual(p.information_prior, 5.5 / 6)

    def test_exclude_target_and_unverified(self):
        rows = [Review("u", "target", {"a": "no"}, 5, True),
                Review("u", "past", {"a": "yes"}, 5, False)]
        p = profiles(rows, {"past": {"a": 1}}, exclude_business="target")["u"]
        self.assertEqual(p.businesses, 0)
        self.assertEqual(p.verified_fraction, 0)
        self.assertIsNone(p.coverage)
        self.assertEqual(p.information_prior, 1)

    def test_compare_only_overlapping_evidence(self):
        rows = [Review(str(i), "b", {"a": "yes", "b": "no"}, 3, True)
                for i in range(4)]
        rows.append(Review("u", "b", {"a": "yes", "b": "unknown"}, 5, True))
        p = profiles(rows, {"b": {"a": 1, "b": 1}})["u"]
        self.assertEqual(p.peer_bias, 0)
        self.assertEqual(p.peer_comparisons, 1)

    def test_duplicate_rejected(self):
        r = Review("u", "b", {"a": "yes"}, 5, True)
        with self.assertRaises(ValueError):
            profiles([r, r], {"b": {"a": 1}})


class SmallReviewerPilot(unittest.TestCase):
    def test_twenty_reviewers_five_history_one_holdout(self):
        """Deterministic diagnostic fixture, not a population accuracy estimate."""
        import json
        from math import sqrt
        from community.review_evaluation import aggregate, eligible_reviews, assess
        from community.review_publication import publication

        weights = dict.fromkeys("abcdef", 1)
        # 20 reviewers x 6 distinct businesses. First five are history.
        # Both channels reflect the same reported experience; no hidden labels
        # are supplied to profiles, publication or candidate weighting.
        baseline = [4, 3, 5, 2, 4, 4]
        businesses = {str(b): weights for b in range(6)}
        history, target = [], []
        roles = {}
        for u in range(20):
            role = ("ordinary" if u < 12 else "strict" if u < 15 else
                    "lenient" if u < 17 else "extreme" if u < 19 else "minority")
            roles[str(u)] = role
            for b, k in enumerate(baseline):
                n = k
                if role == "ordinary":
                    n = max(0, min(6, k + ((u+b)%3-1)))
                elif role == "strict":
                    n = k-1
                elif role == "lenient":
                    n = k+1
                elif role == "extreme":
                    n = 0 if (b+u)%2 == 0 else 6
                elif role == "minority":
                    n = max(0,k-2)
                # Rotate questions to avoid always failing the same criterion.
                answers = {q: "yes" if (i+b+u)%6 < n else "no"
                           for i,q in enumerate(weights)}
                r = Review(str(u), str(b), answers, 1+4*n/6, True)
                (history if b < 5 else target).append(r)
        p = profiles(history, businesses, exclude_business="5")
        self.assertEqual(len(history),100)
        self.assertEqual(len(target),20)
        self.assertTrue(all(v.businesses == 5 and v.peer_comparisons == 5
                            for v in p.values()))
        group = eligible_reviews(history+target)["5"]
        current = publication(history+target,businesses,
                              historical_reviews=history,target_business="5")["5"]
        # Experimental candidate ONLY: centered peer residual variability.
        # Five neutral pseudo-observations shrink the variance estimate.
        # Constant signed bias is reported, not automatically penalized.
        # Scale is provisionally one star, not fitted on the holdout.
        volatility = {u: sqrt(max(0,v.peer_rmse**2-v.peer_bias**2))
                      for u,v in p.items()}
        candidate = {u: v.information_prior /
                     (1 + volatility[u]**2*v.peer_comparisons/(5+v.peer_comparisons))
                     for u,v in p.items()}
        trial = aggregate(group,weights,reviewer_weights=candidate)
        # A genuinely different experience can be observationally identical
        # to an adversarial one: role labels are never used by the algorithm.
        rows = [{"reviewer":u,"fixture_role":roles[u],
                 "history_n":v.businesses,"coverage":v.coverage,
                 "peer_bias":v.peer_bias,"peer_rmse":v.peer_rmse,
                 "peer_volatility":volatility[u],"internal_rmse":v.internal_rmse,
                 "current_prior":v.information_prior,"candidate_prior":candidate[u],
                 "holdout_personal":target[int(u)].personal_score,
                 "holdout_answers":target[int(u)].answers}
                for u,v in p.items()]
        report = {"history_reviews":len(history),"holdout_reviews":len(target),
                  "fixture_reference":1+4*baseline[-1]/6,
                  "stars":sum(r.personal_score for r in group)/len(group),
                  "current_score":current.assessment.score,
                  "current_dispersion":current.assessment.dispersion,
                  "current_color":current.color,
                  "candidate_score":trial.score,
                  "candidate_dispersion":trial.dispersion,
                  "candidate_raw_dispersion":trial.raw_dispersion,
                  "reviewers":rows}
        print("\\nSMALL_REVIEWER_PILOT " + json.dumps(report,sort_keys=True),flush=True)
        self.assertTrue(all(0 < w <= 1 for w in candidate.values()))
        self.assertTrue(all(v.information_prior == 1 for v in p.values()))
        # No superiority assertion: this fixture is a diagnostic, not validation.


    def test_five_dimension_pilot(self):
        """Research-only: vary all five dimensions and preserve question evidence."""
        import json
        from math import log2
        from community.review_evaluation import assess, aggregate, eligible_reviews

        weights = dict.fromkeys("abcdef", 1)
        reference = ["yyyyyn", "yyyynn", "yyyyyy", "yyynnn", "yyyyyn", "yyyyyn"]
        businesses = {str(b): weights for b in range(6)}
        roles = (["ordinary"]*8 + ["strict"]*2 + ["lenient"]*2 +
                 ["all_no", "all_yes", "alternating", "incomplete",
                  "inconsistent", "unverified", "new", "minority"])
        history, target = [], []
        for u, role in enumerate(roles):
            for b, pattern in enumerate(reference):
                if role == "new" and b in (0,1):
                    continue
                a = ["yes" if c == "y" else "no" for c in pattern]
                if role == "ordinary" and (u+b)%3 == 0:
                    i = (u+2*b)%6
                    a[i] = "no" if a[i] == "yes" else "yes"
                if role in ("strict","minority"):
                    for i in [i for i,x in enumerate(a) if x=="yes"][:(2 if role=="minority" else 1)]:
                        a[i]="no"
                if role == "lenient" and "no" in a:
                    a[a.index("no")]="yes"
                if role in ("all_no","all_yes","alternating"):
                    a = [("no" if role=="all_no" or (role=="alternating" and b%2==0) else "yes")]*6
                if role == "incomplete":
                    for i in (0,2,4):
                        a[i]="unknown"
                answers=dict(zip(weights,a))
                known=[x for x in a if x!="unknown"]
                personal=1+4*known.count("yes")/len(known)
                if role=="inconsistent":
                    personal=1 if personal>=3 else 5
                r=Review(str(u),str(b),answers,personal,role!="unverified")
                (history if b<5 else target).append(r)
        p=profiles(history,businesses,exclude_business="5")
        eligible=eligible_reviews(history+target).get("5",[])
        # Five PRIOR verified businesses for candidate history; no target leakage.
        eligible=[r for r in eligible if p[r.reviewer].businesses>=5]
        self.assertEqual(len(eligible),18)
        diagnostics={}
        candidate={}
        for u,v in p.items():
            observations=[]
            for r in history:
                if r.reviewer!=u or not r.verified:
                    continue
                for q,x in r.answers.items():
                    if x not in ("yes","no"):
                        continue
                    peers=[z.answers[q] for z in history if z.business==r.business
                           and z.reviewer!=u and z.verified and z.answers[q] in ("yes","no")]
                    if len(peers)<4:
                        continue
                    # Beta(1,1) smoothing. Excess surprise relative to expected
                    # binary entropy; opposite signed score deviations cannot cancel.
                    py=(1+peers.count("yes"))/(2+len(peers))
                    surprise=-log2(py if x=="yes" else 1-py)
                    entropy=-py*log2(py)-(1-py)*log2(1-py)
                    observations.append(surprise-entropy)
            excess=sum(observations)/len(observations) if observations else None
            # Provisional scales: 1 bit and 1 star. Experience shrinkage,
            # verification gate, historical coverage and current coverage
            # (the latter inside aggregate). No fitted parameters.
            shrink=v.businesses/(5+v.businesses)
            anomaly=max(0,excess or 0)
            internal=v.internal_rmse or 0
            w=v.information_prior/(1+shrink*(anomaly**2+internal**2))
            if v.businesses>=5:
                candidate[u]=w
            diagnostics[u]={"role":roles[int(u)],"verified_fraction":v.verified_fraction,
                            "history_n":v.businesses,"coverage":v.coverage,
                            "internal_rmse":v.internal_rmse,"question_excess_bits":excess,
                            "question_observations":len(observations),
                            "current_prior":v.information_prior,
                            "candidate_prior":candidate.get(u)}
        current=aggregate(eligible,weights,reviewer_weights={u:v.information_prior for u,v in p.items()})
        trial=aggregate(eligible,weights,reviewer_weights=candidate)
        report={"history_reviews":len(history),"target_reviews":len(target),
                "eligible":len(eligible),"reference":1+4*reference[-1].count("y")/6,
                "stars_same_eligible":sum(r.personal_score for r in eligible)/len(eligible),
                "current_score":current.score,"candidate_score":trial.score,
                "current_dispersion":current.dispersion,"candidate_dispersion":trial.dispersion,
                "raw_dispersion":trial.raw_dispersion,"reviewers":diagnostics}
        print("\\nFIVE_DIMENSION_PILOT "+json.dumps(report,sort_keys=True),flush=True)
        self.assertIsNone(diagnostics["17"]["candidate_prior"])
        self.assertIsNone(diagnostics["18"]["candidate_prior"])
        self.assertTrue(all(0<w<=1 for w in candidate.values()))
        # No claim of superiority, or of inferring intent from disagreement.


        # Visit-depth ablation: same answers and historical profiles in every
        # scenario; only independently verified distinct visit counts change.
        # Counts are synthetic, not actual PFC presence records.
        from math import exp
        def visit_factor(n):
            if n < 1:
                raise ValueError("Verified visit required")
            return 2-exp(-(n-1)/8)
        scenarios = {
            "equal_one_visit": {r.reviewer:1 for r in eligible},
            "mixed_independent": {r.reviewer:[1,3,10,20][int(r.reviewer)%4]
                                  for r in eligible},
            "regular_positive": {r.reviewer:20 if roles[int(r.reviewer)] in
                                 ("lenient","all_yes") else 1 for r in eligible},
            "regular_negative": {r.reviewer:20 if roles[int(r.reviewer)] in
                                 ("strict","all_no","minority") else 1 for r in eligible},
        }
        visits_report={}
        for name, counts in scenarios.items():
            # Normalize by a common maximum to preserve aggregate's (0,1]
            # prior contract. Relative influence is unchanged.
            w={u:candidate[u]*visit_factor(n)/2 for u,n in counts.items()}
            a=aggregate(eligible,weights,reviewer_weights=w)
            visits_report[name]={"score":a.score,"dispersion":a.dispersion,
                                 "raw_dispersion":a.raw_dispersion,
                                 "effective_n":a.effective_sample_size,
                                 "counts":counts,"weights":w}
        self.assertAlmostEqual(visits_report["equal_one_visit"]["score"],trial.score)
        self.assertAlmostEqual(visits_report["equal_one_visit"]["dispersion"],trial.dispersion)
        self.assertEqual(visit_factor(1),1)
        self.assertTrue(1<visit_factor(5)<visit_factor(20)<2)
        print("\\nVISIT_DEPTH_PILOT "+json.dumps(visits_report,sort_keys=True),flush=True)


    def test_reassessment_after_new_visit(self):
        """Synthetic temporal fixture; no production persistence changes."""
        import json
        from community.review_evaluation import aggregate, eligible_reviews
        weights=dict.fromkeys("abcdef",1)
        history=[Review(str(u),str(b),dict.fromkeys(weights,"yes"),5,True)
                 for u in range(20) for b in range(5)]
        initial=[Review(str(u),"target",dict.fromkeys(weights,"yes"),5,True)
                 for u in range(20)]
        # Visit sequence is synthetic, distinct and monotonically ordered.
        active={r.reviewer:(1,r) for r in initial}
        versions=[(1,r) for r in initial]
        def reassess(visit,r):
            if not r.verified or r.business!="target" or visit<=active[r.reviewer][0]:
                return False
            active[r.reviewer]=(visit,r)
            versions.append((visit,r))
            return True
        def snapshot():
            rows=[r for _,r in active.values()]
            group=eligible_reviews(history+rows)["target"]
            a=aggregate(group,weights)
            return {"score":a.score,"dispersion":a.dispersion,
                    "reviewers":len(group),"versions":len(versions)}
        before=snapshot()
        changed=lambda u:Review(str(u),"target",dict.fromkeys(weights,"no"),1,True)
        self.assertFalse(reassess(1,changed(0)))
        self.assertFalse(reassess(2,Review("0","target",dict.fromkeys(weights,"no"),1,False)))
        self.assertTrue(reassess(2,changed(0)))
        self.assertFalse(reassess(2,changed(0)))
        isolated=snapshot()
        for u in range(1,10):
            self.assertTrue(reassess(2,changed(u)))
        shared=snapshot()
        self.assertTrue(reassess(3,initial[0]))
        recovery=snapshot()
        self.assertEqual([x["reviewers"] for x in (before,isolated,shared,recovery)],[20]*4)
        self.assertEqual(len(versions),31)
        self.assertAlmostEqual(isolated["score"],4.8)
        self.assertAlmostEqual(shared["score"],3)
        self.assertAlmostEqual(recovery["score"],3.2)
        print("\\nREASSESSMENT_PILOT "+json.dumps({"initial":before,"isolated":isolated,
                  "shared":shared,"recovery":recovery},sort_keys=True),flush=True)
