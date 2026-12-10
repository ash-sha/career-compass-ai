# Draft privacy notice and data handling

Career Compass AI is an independent recruitment discovery service. You can browse reviewed public government opportunities without registering. The official recruiting organisation determines its requirements and makes eligibility decisions.

The authentication provider receives email and password to create and verify accounts. The application stores a verified account identifier, access assignments, and short-lived session digests. A session cookie identifies the signed-in browser.

- Display name and state help orient the profile and preferences.
- Date of birth supports age checks with official cutoff dates.
- Education and work experience support rule checks. Career preferences order recommendations.
- Optional category, disability-related provision, ex-service status and other recruitment-related attributes support applicable rules. Leaving them blank can make an assessment uncertain.
- Watchlists store selected employers. Application dates, status and optional notes help track activity. Notification preferences and read state support optional reminders.

Before beta, explain each optional sensitive field where it is collected and offer a less sensitive input where feasible. Record the privacy notice version and choices. Let users clear optional fields and separately opt in to monitoring or later delivery channels. Provide a way to withdraw those choices.

Authenticated staging uses deterministic assistant answers. A future hosted model should only receive approved public evidence and normalized public intent fields. Keep raw profile fields, private watchlists, tracker notes, raw questions and private tool outputs out of provider requests and operational logs. Restrict log access and redact credentials.

Profile deletion removes live profile and related tracker and reminder data. Account deletion also removes watchlists, subscriptions and their notifications, revokes application sessions and retains a minimal tombstone. Provider identity deletion, requests for access or export, and deletion replay after restore require a verified operating workflow before public signup.

Proposed for review. Retain active private records while the account uses the feature. Expire routine logs and encrypted backup copies after 30 days if supported and consistent with applicable obligations. Publish the operator's contact and request process before signup. Review processor terms, hosting regions, consent, age restrictions and applicable legal obligations separately before onboarding real users.
