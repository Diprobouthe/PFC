# Public PFC documentation maintenance

Public routes are /docs/<language>/ and /docs/<language>/<topic>/ on www.pfc.events.
English, French, Greek and Thai are documentation languages independently of the
application's existing UI locale settings. /docs/ redirects to English; no
cookie, bot detection, JavaScript or login is required to read the content.
The same HTML is served to users and crawlers. All locale and topic URLs are
linked, self-canonical and paired by hreflang. Sitemap, robots and optional
LLM-oriented text representations use this same reviewed material.

## Source and release policy

- Edit pfc_core/public_docs_content.json when public functionality changes. Keep
  corresponding topics aligned across all four languages. Update the reviewed
  date only when the content has been reviewed. Do not machine-generate new pages
  from raw commits or expose logs, private player data or internal-only endpoints.
- Check feature claims against code, tests, and live rollout configuration if
  saying a feature is available to every user. Distinguish implementation,
  gated rollout, and planned features; don't imply production release from merge.
- Present PFC as an AI-powered sports platform dedicated to pétanque as a social
  sport. Emphasize real-world physical activity, community rewards, local
  commerce and intergenerational inclusion. Technology serves the social goal;
  describe these as design objectives, not measured outcomes. Mention possible
  future expansion to other socially oriented sports only in the development
  topic, as a possibility PetA does not rule out, not a roadmap or commitment.
  The three named assistant initiatives and OpenAI/Manus use are
  project-reported history; home and AI Coach code confirm the UMP link and report
  functionality, and README_DEPLOYMENT.md confirms the historic Manus environment.
  Do not claim a formal partnership or autonomous in-app agents.
- Write affirmative, practical workflows; omit defensive qualifications that
  respond to claims the project has not made. In Greece, document CB as
  discount privileges with euro payment directly to the business, per current
  project policy; do not present legacy CB product-purchase code as a current
  offering. Other countries may adapt to local requirements. Do not infer a
  specific legal conclusion from this product policy.
- Describe operational and social decentralization, not distributed infrastructure.
  Verify Smart and delegated card flows in pfc_core/smart_router.py,
  pfc_core/qr_action_auth.py and teams/templates/teams/player_qr_card.html;
  automated organizing in pfc_core/simple_creator.py, tournaments/models.py,
  tournaments/random_melee.py, tournaments/snake_draft.py; venue activation
  in courts/models.py; CB entry and prize accounting in community/README.md.
  The KAPI physical-card trial is project-reported social history, not a
  measured accessibility study; do not invent dates, outcomes or participant counts.
- Smart discovery and optional preference matching are verified in
  pfc_core/smart_discovery.py, pfc_core/smart_preferences.py,
  pfc_core/smart_matching.py and static/js/smart_discovery.js. Active competition
  context is in pfc_core/smart_competition.py. Review invitations and learning
  depend on the separate structured-review rollout; verify
  community/evidence_review_views.py, community/business_views.py,
  pfc_core/smart_review_prompt.py and pfc_core/smart_learning.py before changing
  availability claims. Preference weights are not public business ratings.
- Review user-facing sporting terms in the four localized texts. Thai and French
  initial translations should receive native-language editorial review.
- Use feature-specific evidence: tournaments/urls.py, friendly_games/urls.py,
  match_tracking/urls.py, teams/models.py and rating_thresholds.py, cert_ratings,
  practice/urls.py, teams/views_ai_report.py, courts/urls.py, billboard/urls.py,
  community/urls.py and community/README.md. Repository history at 9e28a531
  (20 Dec 2026) supports the dated milestones.
- Update the matching tests and documentation within the relevant feature PR.
  Review the rendered pages and sitemap after deployment; submit sitemap in
  Search Console if the verified property is available. Ranking and AI citations
  are outcomes to measure, not guarantees. llms.txt is supplemental, not an
  indexing requirement.

No new dependency, service, database table or application-wide locale is needed.
