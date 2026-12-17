# Decisions

PSells is an application for tracking a reselling business: the products held,
the sales made, items returned to suppliers, and payouts to a partner. This file
records the notable design choices and why; see the README for what the project
is and DATA_MODEL for how the data is structured. Kept short, the interesting
calls only, not every detail, and no specific business figures.

## Index by area

The decisions that shape PSells, grouped by what they concern. The decisions
themselves follow in the order they were made, which is kept because the
reasoning often depends on what came before. One later replaced, in whole or
in part, says so in its last line and points to what replaced it. Smaller
decisions, about 100 more, were cut on 13 October 2026 to keep this file
readable; they are in its history in git, up to commit 7ecee20.

### Data and business rules

- [Store facts, compute the rest](#store-facts-compute-the-rest)
- [History stays fixed](#history-stays-fixed)
- [Money is stored as whole cents](#money-is-stored-as-whole-cents)
- [Money is compared with a tolerance only where it is still a fraction](#money-is-compared-with-a-tolerance-only-where-it)
- [Nothing derived is stored, including how many units have sold](#nothing-derived-is-stored-including-how-many-units-have)
- [The retail-discontinued flag says what it means](#the-retail-discontinued-flag-says-what-it-means)
- [The partner-share value became two columns](#the-partner-share-value-became-two-columns)
- [Deleting a product with history is refused](#deleting-a-product-with-history-is-refused)
- [The schema carries the rules it can carry, and says which it cannot](#the-schema-carries-the-rules-it-can-carry-and)
- [Why a product ran out is worked out, not recorded](#why-a-product-ran-out-is-worked-out-not)
- [A wrong record is corrected, and the correction is kept](#a-wrong-record-is-corrected-and-the-correction-is)
- [Categories and conditions are lists to choose from](#categories-and-conditions-are-lists-to-choose-from)
- [An item arrives before it is researched, and its stage is worked out](#an-item-arrives-before-it-is-researched-and-its-stage-is-worked-out)
- [Photos are files, kept without their metadata](#photos-are-files-kept-without-their-metadata)
- [The profit is at the listed price, and an edit stays on its item](#the-profit-is-at-the-listed-price-and-an-edit-stays-on-its-item)

### Storage and the database

- [JSON, then SQLite](#json-then-sqlite)
- [PostgreSQL only, and the tests run on it](#postgresql-only-and-the-tests-run-on-it)
- [The move from SQLite was one transaction, checked before it committed](#the-move-from-sqlite-was-one-transaction-checked-before)
- [Schema changes to an existing database are migration files, applied by hand](#schema-changes-to-an-existing-database-are-migration-files)

### Code structure and tests

- [Tests fake the commercial terms rather than reading them](#tests-fake-the-commercial-terms-rather-than-reading-them)
- [The features were tested before any of them was taken apart](#the-features-were-tested-before-any-of-them-was)
- [Warnings fail the tests](#warnings-fail-the-tests)
- [The sample data is generated, by the application's rules](#the-sample-data-is-generated-by-the-applications-rules)

### The API and the web pages

- [The API is a second way in, not a second implementation](#the-api-is-a-second-way-in-not-a)
- [Money crosses the wire as whole cents](#money-crosses-the-wire-as-whole-cents)
- [The endpoints are synchronous on purpose](#the-endpoints-are-synchronous-on-purpose)
- [The web pages call the application's functions directly, not the API](#the-web-pages-call-the-applications-functions-directly-not)
- ["Templates never compute" is enforced by reading them](#templates-never-compute-is-enforced-by-reading-them)
- [A save redirects; a refusal shows the form again](#a-save-redirects-a-refusal-shows-the-form-again)
- [Every list is one function, served three ways](#every-list-is-one-function-served-three-ways)
- [PSells is not an installable app](#psells-is-not-an-installable-app)
- [One Items page replaces four lists](#one-items-page-replaces-four-lists)
- [One vocabulary on the pages: Items, Partner share, Price](#one-vocabulary-on-the-pages-items-partner-share)
- [An item opened from Items goes back to its view](#an-item-opened-from-items-goes-back-to-its-view)
- [An item waits from its listing; the off-the-website views show listed items](#an-item-waits-from-its-listing)
- [A one-time list to ask the partner for a lower share](#a-one-time-list-to-ask-for-a-lower-partner-share)
- [The Price drops and Partner share review lists are removed](#the-review-lists-are-removed)
- [An item can be kept off the website on purpose](#an-item-can-be-kept-off-the-website-on-purpose)
- [The home-screen icon is served; the app is not](#the-home-screen-icon-is-served-the-app-is-not)

### Security and the login

- [Real data stays out of the repo](#real-data-stays-out-of-the-repo)
- [Commercial terms live outside the repository](#commercial-terms-live-outside-the-repository)
- [The private CA can sign for one name and no address](#the-private-ca-can-sign-for-one-name-and)
- [nginx is the only way in, and the application believes nobody else](#nginx-is-the-only-way-in-and-the-application)
- [One name is answered, and every other refused](#one-name-is-answered-and-every-other-refused)
- [No scripts on any page](#no-scripts-on-any-page)
- [Passwords are hashed with Argon2id, and only length is required](#passwords-are-hashed-with-argon2id-and-only-length-is)
- [Sessions live in the database, and the database keeps only their hash](#sessions-live-in-the-database-and-the-database-keeps)
- [Every route needs a session, and one check says so](#every-route-needs-a-session-and-one-check-says)
- [A form token alongside the browser-label check, not instead of it](#a-form-token-alongside-the-browser-label-check-not)
- [The demo's login is public, and its records are put back every night](#the-demos-login-is-public-and-its-records-reset-nightly)
- [Other devices reach the Mac through Tailscale, not the Wi-Fi](#other-devices-reach-the-mac-through-tailscale-not-the-wi-fi)
- [One dated scan exception, for a Python flaw no release fixes yet](#one-dated-scan-exception-for-a-python-flaw-no-release-fixes-yet)

### Containers and the Mac

- [Nothing is reachable beyond this machine](#nothing-is-reachable-beyond-this-machine)
- [A backup is a dump that has been restored](#a-backup-is-a-dump-that-has-been-restored)
- [Everything CI runs is pinned to its contents](#everything-ci-runs-is-pinned-to-its-contents)
- [An unfixable scan finding gets a dated exception, for the image it is in](#an-unfixable-scan-finding-gets-a-dated-exception-for)
- [PSells builds its own nginx image](#psells-builds-its-own-nginx-image)
- [Each backup leaves the Mac, encrypted, and is proved](#each-backup-leaves-the-mac-encrypted-and-proved)
- [The Mac says when a job fails](#the-mac-says-when-a-job-fails)
- [A certificate is warned about while it can still be renewed](#a-certificate-is-warned-about-while-it-can-be-renewed)
- [The app has a fixed address too](#the-app-has-a-fixed-address-too)

### AWS and Terraform

- [The cloud phases cost nothing, ever](#the-cloud-phases-cost-nothing-ever)
- [The cloud holds invented records only](#the-cloud-holds-invented-records-only)
- [No long-lived keys, and no SSH](#no-long-lived-keys-and-no-ssh)
- [Secrets live in Parameter Store and are written out at deploy](#secrets-live-in-parameter-store-and-are-written-out)
- [Terraform does not manage the access it runs with, or any secret](#terraform-does-not-manage-the-access-it-runs-with)
- [The managed database and the load balancer run on a switch](#the-managed-database-and-the-load-balancer-run-on)

### CI/CD

- [CI reaches AWS with OpenID Connect, not a stored key](#ci-reaches-aws-with-openid-connect-not-a-stored)
- [The pipeline can deploy and do nothing else on the server](#the-pipeline-can-deploy-and-do-nothing-else-on)
- [What runs is what was scanned](#what-runs-is-what-was-scanned)
- [A deploy waits for every check](#a-deploy-waits-for-every-check)
- [A deploy is checked from outside, and rolled back by hand](#a-deploy-is-checked-from-outside-and-rolled-back)
- [The agent's scan does not hold back a deploy](#the-agents-scan-does-not-hold-back-a-deploy)
- [A deploy applies each migration before the new app starts](#a-deploy-applies-each-migration-before-the-new-app-starts)

### Monitoring

- [Only the demo is watched](#only-the-demo-is-watched)
- [Two SLIs, one from each side](#two-slis-one-from-each-side)
- [One alert, on the symptom](#one-alert-on-the-symptom)
- [The failure was planned, real and written up as if it were not](#the-failure-was-planned-real-and-written-up-as)

### Kubernetes

- [Kubernetes runs on the Mac, with kind, and the sample records only](#kubernetes-runs-on-the-mac-with-kind-and-the)
- [nginx and the app share one pod](#nginx-and-the-app-share-one-pod)
- [A real cluster in CI, and Deploy waits for it](#a-real-cluster-in-ci-and-deploy-waits-for)

### Analytics

- [The ETL reads as a read-only role](#the-etl-reads-as-a-read-only-role)
- [The ETL asks psells for every figure](#the-etl-asks-psells-for-every-figure)
- [The analysis is shown on a page in PSells, not in Power BI](#the-analysis-is-shown-on-a-page-in-psells)
- [Each analytics figure is worked out once, in a warehouse view](#each-analytics-figure-is-worked-out-once-in-a)
- [Margin is summed profit over summed revenue; sell-through is units sold over units received](#margin-is-summed-profit-over-summed-revenue-sell-through)
- [The style block and its hash are checked where they meet](#the-style-block-and-its-hash-are-checked-where)
- [A style change that spans commits keeps the running app's hash until the rebuild](#a-style-change-that-spans-commits-keeps-the-running)

### The public website

- [The public website gets a snapshot of ten fields, pushed from the Mac](#the-public-website-gets-a-snapshot-of-ten-fields-pushed-from)
- [The sync reads as a role that sees only the website columns](#the-sync-reads-as-a-role-that-sees-only-the-website)
- [A retry sends the data as it is then, and one sync runs at a time](#a-retry-sends-the-data-as-it-is-then-and-one)

### Documents

- [A runbook procedure is tried before it is written down](#a-runbook-procedure-is-tried-before-it-is-written-down)
- [Decisions keep their order, with an index by area](#decisions-keep-their-order-with-an-index-by-area)
- [PSells is kept, not grown: maintenance from 22 October 2026](#psells-is-kept-not-grown-maintenance-from-22-october-2026)
- [An item is listed when Pierre says so](#an-item-is-listed-when-pierre-says-so)

## The decisions, in the order they were made

- <a id="json-then-sqlite"></a>**JSON, then SQLite.** Started with JSON storage because it maps directly onto
  Python's lists and dicts, preserves value types, and keeps the early model
  simple while the data structure is being worked out. The move to SQLite
  happened once querying and relationships became the point: items, sales,
  returns and payments needed reliable links, real queries, and a storage layer
  able to refuse bad data rather than one trusting the application to be careful
  every time.
  *Later replaced, in whole or in part: [PostgreSQL only, and the tests run on it](#postgresql-only-and-the-tests-run-on-it).*

- <a id="store-facts-compute-the-rest"></a>**Store facts, compute the rest.** Only raw facts are saved (an item exists, a
  sale happened, a payment was made). The stored data is the source of truth, and
  everything derived (available stock, revenue, profit, partner totals, the
  dashboard) is calculated from it, never stored. Storing derived values just
  lets them drift out of sync with the facts.

- <a id="history-stays-fixed"></a>**History stays fixed.** Each sale records its own figures at the moment it
  happens, so later changes to an item never rewrite the numbers on past sales.
  For example, changing an item's price later does not change the price recorded
  on an earlier sale. A record entered wrongly can still be corrected, but
  only as itself and never by a change elsewhere; see "A wrong record is
  corrected, and the correction is kept" below.

- <a id="real-data-stays-out-of-the-repo"></a>**Real data stays out of the repo.** Actual inventory and financials are never
  committed, preventing accidental exposure of business data. Everything under
  the data folder is ignored with no exceptions, so no rule has to be trusted to
  tell real records from fake ones. Invented sample data lives in its own folder
  and is copied into place by anyone who wants to run the app.

- <a id="commercial-terms-live-outside-the-repository"></a>**Commercial terms live outside the repository.** The default partner
  percentage is a real business term, so it is read from a configuration file
  under the ignored data folder rather than written into the source. The code
  ships with a placeholder sample instead. This keeps the figure private in a
  public repository, and it means renegotiating the rate is a one-line edit in
  one file rather than a code change.

- <a id="tests-fake-the-commercial-terms-rather-than-reading-them"></a>**Tests fake the commercial terms rather than reading them.** Because the
  default partner percentage lives in an ignored configuration file, a test that
  exercised the default mode for real would depend on a private figure and would
  fail anywhere that file does not exist, which includes every automated run on a
  build server. Tests replace the function that reads the configuration with one
  returning an invented number. That keeps the real term out of a public
  repository and keeps the tests independent of the machine running them.

- <a id="money-is-stored-as-whole-cents"></a>**Money is stored as whole cents.** Floating-point arithmetic cannot represent
  most decimal fractions exactly, so the same formula returns an exact result for
  one price and a value trailing a string of nines for another, with nothing
  about a case to say in advance which it will be. Real sale records were already
  carrying that damage. SQLite offers no decimal or money type, and its floating
  type reproduces the problem inside the database, so monetary values are stored
  as integers counting cents. They then sum and compare exactly, which is what
  makes a storage migration verifiable as an exact match rather than a match
  within a tolerance. The cost is that cents and dollars look alike in code, so
  the conversion happens in two helpers and nowhere else. Rounding is applied at
  one point only, where a partner cut is computed from a percentage, and it
  rounds to the nearest cent rather than truncating, because truncation loses a
  cent on exactly the values that carry the floating-point damage.

- <a id="money-is-compared-with-a-tolerance-only-where-it"></a>**Money is compared with a tolerance only where it is still a fraction.** Test
  assertions against stored money are exact, because stored money is an integer
  number of cents. The tolerance remains only for a figure computed from a
  percentage before it has been rounded to a cent. Quantities, being whole
  numbers, are compared exactly and always were.

- <a id="nothing-derived-is-stored-including-how-many-units-have"></a>**Nothing derived is stored, including how many units have sold.** The rule
  above had one exception: units sold was a stored number that recording a sale
  incremented, and units received was reduced whenever stock went back to the
  partner. Both are now computed from the sales and returns tables, and the
  stored intake figure means what its name says. Recording a sale or a return
  became a single insert with no second value to keep in step, and the original
  intake quantity, which the old behaviour overwrote and lost, is now kept. This
  reverses an earlier decision to document the old meaning of that field rather
  than change it. The reversal was taken because the storage layer was being
  rebuilt anyway and because no return had ever been recorded, so there was
  nothing to reconstruct; the same change made later would mean recovering intake
  figures from partial history.

- <a id="the-retail-discontinued-flag-says-what-it-means"></a>**The retail-discontinued flag says what it means.** The field was renamed to make
  clear that it describes the retail market and not this business. It records
  that a product is no longer sold at major retailers, so no retail price exists
  to take a percentage of. It does not mean the product was dropped here: this is
  a reselling business, and such a product is still held, still listed, still
  sold, and still counted in stock. The old name carried a strong conventional
  meaning that contradicted the actual one, which is a different problem from a
  field whose name is merely imprecise, and a column name is read by every future
  query rather than only by the person who wrote it.

- <a id="the-partner-share-value-became-two-columns"></a>**The partner-share value became two columns.** One column held a percentage
  for one mode and a cash amount for another, with a second column deciding which
  it was. That cannot be range-checked, since a percentage stops at one hundred
  and an amount does not, and once money counts cents the column would hold two
  different units with nothing to tell them apart. Splitting it lets the database
  state the rule directly: each mode allows exactly one shape, and the mode is
  still stored rather than inferred from which column is filled, for the same
  reason the retail flag is explicit.

- <a id="deleting-a-product-with-history-is-refused"></a>**Deleting a product with history is refused.** Deleting a product used to
  leave its sales pointing at nothing. Cascading the delete was rejected because
  it would remove those sales along with the product, silently changing revenue,
  profit and the balance owed to a real person, with no error and no way back
  except a backup; that also contradicts the rule that history stays fixed, which
  is the reason each sale freezes its own figures. Marking products deleted
  rather than removing them was considered and deferred, because hiding a product
  from a list is a different question from what a delete should do to history,
  and it can be added later. Refusing is the option that loses nothing and can
  still be changed; the other two are harder to walk back.

- <a id="the-schema-carries-the-rules-it-can-carry-and"></a>**The schema carries the rules it can carry, and says which it cannot.** A
  declared column type in SQLite is close to advisory, so enforcement lives in
  constraints rather than in the type names: required fields, bounded
  percentages, valid modes, the shape each mode allows, real calendar dates, and
  foreign keys that refuse to create an orphan. Foreign keys are off by default
  in SQLite and are switched on per connection, which means a schema can look
  protected while enforcing nothing. Two rules cannot be expressed this way at
  all, because they span more than one row and constraints may not contain
  subqueries: that available stock never goes negative, and that an intake figure
  is never edited below what has already sold and returned. Those stay in the
  application, and saying so plainly is better than assuming the database is
  covering them.

- <a id="the-features-were-tested-before-any-of-them-was"></a>**The features were tested before any of them was taken apart.** Ten functions
  prompted and printed and none had an automated test, which is why building an
  HTTP layer started with writing those tests rather than with writing an
  endpoint. Input is faked and output captured, so a test drives a menu function
  the way a person does. Written first, they pin what the application already
  does and prove an extraction changed nothing. Written afterwards they would
  only describe code that had already moved, and the one thing worth knowing,
  whether it still behaves the same, would be unknowable.

- <a id="the-api-is-a-second-way-in-not-a"></a>**The API is a second way in, not a second implementation.** Every figure the
  endpoints return comes from the functions the command line already uses:
  stock from the products view, the partner cut from the one function that
  computes it, the dashboard from the one function that totals it. Two copies of
  a business rule do not stay equal, and the failure is silent, because both
  answers look reasonable. Tests assert that the API's figures equal a direct
  call to those same functions, so the rule is checked on every run rather than
  remembered.

- <a id="money-crosses-the-wire-as-whole-cents"></a>**Money crosses the wire as whole cents.** The same reasoning that put
  integers in the database: exact, no rounding in transit, and no decision about
  presentation made in a layer that has no business making one. Field names say
  so, so a value cannot be mistaken for dollars. Formatting belongs to whatever
  is showing a figure to a person, which is the interface that comes next.

- <a id="the-endpoints-are-synchronous-on-purpose"></a>**The endpoints are synchronous on purpose.** The obvious style for this
  framework is asynchronous, and it would be wrong here. Asynchronous code helps
  only when a function waits on something that can yield while waiting, and the
  database driver in use cannot: it blocks. An asynchronous endpoint calling it
  would hold up every other request on the server. Plain functions are run on a
  thread pool instead, which suits blocking work. The consequence is that one
  request can touch two threads, and the driver refuses a connection used from a
  thread other than the one that opened it, so each request opens its own
  connection and closes it at the end.

- <a id="the-web-pages-call-the-applications-functions-directly-not"></a>**The web pages call the application's functions directly, not the API.** The
  pages and the API run in one process, and a page could have fetched its data
  from the API over the network instead. That would have doubled the work for
  every page, needed an HTTP client and a configured address, risked one request
  waiting on another inside the same small pool of threads, and made every page
  test depend on a running server. Calling the same functions the command line
  calls satisfies the rule that matters, one implementation of every business
  rule, and three narrower rules keep it honest: a page route does no arithmetic
  on money, stock or partner share; wherever a page shows a figure the API also
  serves, a test asserts the two agree; and templates format and never compute.

- <a id="templates-never-compute-is-enforced-by-reading-them"></a>**"Templates never compute" is enforced by reading them.** A test comparing
  page and API only catches a figure that disagrees, and a template recomputing
  profit correctly would pass it. So the tests parse every template the way the
  template engine does and fail on any arithmetic, and on any formatting filter
  other than the one that renders money. Adding a filter is therefore a decision,
  and the question to ask is whether it formats or computes.

- <a id="a-save-redirects-a-refusal-shows-the-form-again"></a>**A save redirects; a refusal shows the form again.** Every form answers a
  successful save by sending the browser to another page to load, so refreshing
  cannot repeat it, which matters most for a sale: a repeated sale is a second
  sale with a second partner cut. A refusal writes nothing and shows the same
  form with a sentence beside each field that is wrong and everything already
  typed kept. Input that is wrong in itself and input the stock disagrees with
  are answered differently, the same distinction the API makes.

- <a id="postgresql-only-and-the-tests-run-on-it"></a>**PostgreSQL only, and the tests run on it.** The move off SQLite could have
  kept SQLite for the tests, in memory and with nothing to start, while
  production ran PostgreSQL. That would mean two schemas and two dialects, and
  every test passing against an engine that never runs the business. So SQLite
  was retired after the one-time move, and the suite runs against a real
  PostgreSQL: a throwaway one of its own, never the real one, each test inside a
  transaction that is rolled back. The price is that running the tests needs
  Docker.

- <a id="the-move-from-sqlite-was-one-transaction-checked-before"></a>**The move from SQLite was one transaction, checked before it committed.**
  Every row was copied with its id, and nothing was kept until the result
  matched the source in every row and column, every product's stock and partner
  cut, and every dashboard figure, each worked out by the same functions on both
  sides. Money being whole cents made that an exact comparison rather than one
  within a tolerance. A verified copy of the SQLite database was archived first,
  and the first PostgreSQL backup was restored before it was trusted.

- <a id="nothing-is-reachable-beyond-this-machine"></a>**Nothing is reachable beyond this machine.** Inside a container the server
  must listen on every interface, so the protection moved to how the port is
  published, which is to this machine only. The database publishes no port at
  all; only the application reaches it, and the terminal application runs inside
  the application's container rather than on the host. Its password lives in a
  file kept out of the repository and out of every image, and every setting is
  required, so a missing one stops the stack with a sentence instead of starting
  a database with no password.
  *Later replaced, in whole or in part: [Other devices reach the Mac through Tailscale, not the Wi-Fi](#other-devices-reach-the-mac-through-tailscale-not-the-wi-fi).*

- <a id="a-backup-is-a-dump-that-has-been-restored"></a>**A backup is a dump that has been restored.** Each daily dump is restored
  into a throwaway database and its products counted against the live database
  before any older copy is deleted. The schedule moved from cron to macOS's own
  scheduler, which runs a missed job when the machine wakes; cron skipped every
  morning the laptop slept through. Every copy of the real database is still on
  the same disk as the database, which is the largest risk left. The cloud
  phases did not solve it, because the real records do not go to the cloud;
  the copy off the machine needs a free home that outlasts them.
  *Later replaced, in whole or in part: [Each backup leaves the Mac, encrypted, and is proved](#each-backup-leaves-the-mac-encrypted-and-proved).*

- <a id="warnings-fail-the-tests"></a>**Warnings fail the tests.** A deprecation printed in a summary is read once
  and then ignored until the thing it warns about is removed. As an error it
  fails the day it appears. One known warning is allowed, matched on its exact
  text. On its first run the setting found a real leak: test connections that
  were never closed.

- <a id="everything-ci-runs-is-pinned-to-its-contents"></a>**Everything CI runs is pinned to its contents.** A tag names a version and
  can be moved to different code after it is published, which is how a widely
  used scanning action was turned against its users in March 2026. Every action
  is pinned to a commit and every image to a digest, every workflow can only
  read the repository, and the built image is scanned for known
  vulnerabilities, failing on a serious one that has a fix and listing the rest.
  Pins age, so Dependabot proposes each update and the same checks judge it.

- <a id="the-private-ca-can-sign-for-one-name-and"></a>**The private CA can sign for one name and no address.** Trusting a CA of
  one's own normally means trusting it for every site, so its key would be as
  valuable as any file on the machine. Its certificate carries a name
  constraint that permits only the one name PSells is served on and excludes
  every IP address, marked critical so that software unable to enforce it must
  refuse the certificate. A constraint limits only the kinds of name it lists,
  which is why the addresses are excluded explicitly. The tests prove the limit
  the only convincing way: they have the CA sign certificates for other names
  and for addresses and check each is refused, beside one for the permitted
  name that is accepted. The CA's key lives outside the project; the server's
  key lives under the ignored data folder, and neither reaches the repository
  or an image. Server certificates last just under the limit browsers apply to
  public ones, so renewing is routine, and the script refuses to sign one that
  would outlive its CA, judged by the sentence openssl prints rather than its
  exit status, which one version gets wrong.

- <a id="nginx-is-the-only-way-in-and-the-application"></a>**nginx is the only way in, and the application believes nobody else.** The
  application publishes no port, so every request passes through the proxy's
  configuration. The application takes the scheme and client address from
  forwarded headers only when the connection comes from the proxy's one fixed
  address, which needed a fixed address range for the stack's network. The
  proxy sets those headers from what it saw rather than adding to what the
  client sent, and passes the browser's host unchanged, because the server
  reads the host from that header and the cross-site check compares it with
  the page's origin. A wider trust, the whole network or everyone, was
  considered and refused: whoever is trusted can claim a request arrived over
  HTTPS.

- <a id="one-name-is-answered-and-every-other-refused"></a>**One name is answered, and every other refused.** A request for any other
  name is refused in the handshake, answered 421 if it names another host only
  inside the request, or redirected to the one name if it arrives over plain
  HTTP. The cross-site check only ever guarded writes; answering any name left
  pages readable by a hostile site that points its own name at this machine,
  which is called DNS rebinding. The redirect names its target in full rather
  than echoing the host it was sent, so it can only ever lead to PSells. Each
  place PSells runs answers its own one name: the name, its certificate and
  the redirect live in a small folder per place, and the proxy's configuration
  includes whichever is mounted, so every other rule is written once for all.

- <a id="no-scripts-on-any-page"></a>**No scripts on any page.** The pages use none, so the
  Content-Security-Policy allows none, and allows the one style block by the
  hash of its exact text rather than allowing inline styles in general. Forms may post only to
  PSells, and no other site may frame it. A hash covers exact bytes, so a test
  renders a page, hashes its style block and fails, naming the new hash, if the
  template and the policy drift apart. Headers are added on error responses too,
  and all in one place, because the proxy silently drops a server's headers
  from any location that adds one of its own.

- <a id="passwords-are-hashed-with-argon2id-and-only-length-is"></a>**Passwords are hashed with Argon2id, and only length is required.** Argon2id
  is the current first choice for password storage, deliberately slow and
  memory hungry so a copied table is expensive to guess against. A maintained
  library does it, rather than a hand-written format around the standard
  library's scrypt, because the salt, the stored parameters, the constant-time
  comparison and the upgrade path are all easy to get subtly wrong. Its
  parameters travel inside each hash, so a hash made with weaker ones is
  replaced at the next login. A password must be at least fifteen characters
  and nothing else: rules demanding digits or symbols push people towards
  predictable patterns. Fifteen is what NIST SP 800-63B asks of a password
  that is the only factor; the first version allowed ten, raised when Phase 06
  put the login on a public address. A shorter password set before then still
  logs in; the rule applies when a password is set. An unknown username still costs one full check, so a
  refusal takes as long whether or not the name exists.

- <a id="sessions-live-in-the-database-and-the-database-keeps"></a>**Sessions live in the database, and the database keeps only their hash.**
  The cookie carries a long random value; the table keeps its SHA-256 digest,
  so neither the database nor a backup holds anything a browser could present.
  A plain hash suffices because the value is random, with nothing to guess.
  Logging out deletes the row, so a copied cookie stops working at once, which
  a signed cookie holding the session itself could not do before it expired,
  and a table needs no signing secret. A session ends two hours after it was
  last used or twelve after it began; that is worked out from the two times
  rather than stored, like every other derived figure, in the same statement
  that marks the session used, so two requests at once cannot disagree.
  Changing the password ends every session.

- <a id="every-route-needs-a-session-and-one-check-says"></a>**Every route needs a session, and one check says so.** The check is a
  dependency set on the router, not on each route, so a route added later
  cannot be added without it; the login page is alone on a router without one.
  A test does not list the protected routes: it asks the application for every
  route it has, calls each without a session, and fails if any route sits
  outside the checked routers. Pages without a session are sent to the login
  page; the API answers 401. The machine-readable description of the API is
  behind the login too. The check reads the database, so it is a plain function
  rather than middleware, which would have to be asynchronous.

- <a id="a-form-token-alongside-the-browser-label-check-not"></a>**A form token alongside the browser-label check, not instead of it.** Each
  session has its own token, which every form carries in a hidden field and
  every write must send back; a program sends it in a header, and learns it
  from an endpoint whose answer another site cannot read. The label check stays
  in front: either stops a forged write alone, the token does not depend on the
  browser's labels, and the labels are what cover the login form, which has no
  session and so no token. The token is compared in constant time.

- <a id="schema-changes-to-an-existing-database-are-migration-files"></a>**Schema changes to an existing database are migration files, applied by
  hand.** The schema file builds tables only when a database is first created.
  A change is also written as a file that only adds, applied once after a
  backup, in a single transaction that stops at the first error. The same
  statements then live in two places, so a test builds a database both ways and
  compares every column, constraint, index and view. A migration tool that
  records which files have run was considered and waits for the managed
  database later on, when there will be more than one change to track.
  *Later replaced, in whole or in part: [A deploy applies each migration before the new app starts](#a-deploy-applies-each-migration-before-the-new-app-starts).*

- <a id="the-cloud-phases-cost-nothing-ever"></a>**The cloud phases cost nothing, ever.** PSells is for learning and for job
  applications; the cloud does not help run the business. AWS no longer gives
  new accounts a year of free use but a free plan that cannot be charged and
  closes after six months, or when its credits run out. The account stays on
  that plan and is never upgraded, so no bill is possible, and the cloud
  phases are done inside those six months. What lasts is the repository and
  the code that rebuilds the server, not a permanent public address.

- <a id="the-cloud-holds-invented-records-only"></a>**The cloud holds invented records only.** The server runs the sample data
  and the placeholder partner percentage. The real records stay on the Mac,
  where the business is run, and a script that finds the real configuration
  refuses to deploy or back up. Putting the real business on a public server
  would have meant real figures behind a password-only login on the internet,
  for no benefit to the business.

- <a id="no-long-lived-keys-and-no-ssh"></a>**No long-lived keys, and no SSH.** The daily AWS login is a user with its
  own passkey, and the command line signs in through the browser for hours at
  most, rather than holding an access key that works until someone deletes it.
  AWS's usual answer for people, Identity Center, needs an organisation, and
  joining one upgrades the account to paid. The server has no SSH port and no
  key pair: a shell on it comes through AWS's Session Manager, over the same
  short-lived login, and the firewall admits 80 and 443 only.

- <a id="secrets-live-in-parameter-store-and-are-written-out"></a>**Secrets live in Parameter Store and are written out at deploy.** The
  database password is generated inside AWS as an encrypted parameter, free on
  the standard tier, and the deploy script writes it into a root-only settings
  file. Secrets Manager's rotation was more than a demonstration database
  needs.

- <a id="terraform-does-not-manage-the-access-it-runs-with"></a>**Terraform does not manage the access it runs with, or any secret.** The
  IAM user it runs as, its group and the root user are left out, so no plan
  can remove the way back in. The database password stays a parameter made by
  hand, because a managed value is copied into the state in plain text; only
  its path is written in the code. The address the budget's alerts go to is
  read from a file git ignores.

- <a id="ci-reaches-aws-with-openid-connect-not-a-stored"></a>**CI reaches AWS with OpenID Connect, not a stored key.** A workflow run
  presents a token GitHub signs, naming the repository and branch; AWS trades
  it for a role for fifteen minutes. The role trusts one exact subject: main of
  this repository, by name and by the numeric IDs GitHub now includes, so a
  recycled name cannot match. A key stored as a secret would have worked until
  someone deleted it, from any branch that could read it.

- <a id="the-pipeline-can-deploy-and-do-nothing-else-on"></a>**The pipeline can deploy and do nothing else on the server.** The role may
  send one SSM document, which takes a commit hash and an image digest checked
  against patterns before anything runs, to the server tagged psells. AWS's
  generic shell document would have been simpler and would have let anyone who
  could change a workflow run anything as root.

- <a id="what-runs-is-what-was-scanned"></a>**What runs is what was scanned.** The image is built for amd64 and arm64 on
  native runners, scanned, and published to GHCR, free for a public image; the
  server pulls it by digest and stops building. The scanner runs where nothing
  can be published, and the job that publishes runs no third-party code and
  refuses an image whose ID differs from the scanned one. A deploy takes
  seconds instead of ten minutes.

- <a id="a-deploy-waits-for-every-check"></a>**A deploy waits for every check.** It runs only when Tests, Lint, Security,
  Image and Kubernetes have all passed for that exact commit on main. Keeping
  the five workflows separate, each with its badge, meant a gate that asks
  GitHub for their results rather than one workflow that does everything.
  *Later replaced, in whole or in part: [The agent's scan does not hold back a deploy](#the-agents-scan-does-not-hold-back-a-deploy).*

- <a id="a-deploy-is-checked-from-outside-and-rolled-back"></a>**A deploy is checked from outside, and rolled back by hand.** It fails
  unless the server reports the digest it was sent and the site answers over
  trusted HTTPS. Rolling back is the same workflow with an earlier commit,
  which reuses that commit's scanned image. An automatic rollback was more
  logic to test, and could not undo a change to the database anyway.

- <a id="the-managed-database-and-the-load-balancer-run-on"></a>**The managed database and the load balancer run on a switch.** Priced
  before anything was built, RDS and an Application Load Balancer come to
  about USD 50 a month together, against credits that had to last six months
  for everything else. Running them all the time would have closed the free
  account early. So both are described in Terraform behind one variable,
  switched on while they were built and proved, and switched off again; the
  code is the evidence, and the switch shows them again when needed. RDS on
  its own all the time, or skipping the phase, were the alternatives.

- <a id="why-a-product-ran-out-is-worked-out-not"></a>**Why a product ran out is worked out, not recorded.** "Sold out",
  "Returned", or a mix such as "2 sold, 1 returned of 3" follows from the
  quantities products_view already derives, so nothing new is stored and the
  reason cannot disagree with the stock. It is one psells function, which the
  page, the API and the terminal all call.

- <a id="every-list-is-one-function-served-three-ways"></a>**Every list is one function, served three ways.** Each list is a psells
  function. The page, the API route and the menu option each call it and only
  format the answer, and tests compare the page with the API and the terminal
  with the API, row by row. The API's existing routes are unchanged; the lists
  are new routes with response models of their own. The pages are at
  /out-of-stock, /sales-history, /returns-history and /payments-history,
  because /sales and /payments already belonged to the API and a form.
  *Later replaced, in part: [One Items page replaces four lists](#one-items-page-replaces-four-lists).*

- <a id="an-unfixable-scan-finding-gets-a-dated-exception-for"></a>**An unfixable scan finding gets a dated exception, for the image it is in.**
  The nginx image's pcre2 had a high-severity flaw for which no nginx image
  had a fix. nginx uses pcre2 only to evaluate the regular expressions in its
  configuration, and PSells' has none. So nginx's failing scan skips that one
  flaw, in that one version, with the reason written beside it, until a date;
  from that date the job fails until someone looks again. A test fails if a
  regular expression is ever added, if the exception reaches the app's scan,
  or if it outlives its date. Turning the scan off for nginx, or moving to an
  older nginx that Dependabot proposed, were the alternatives, and both were
  worse.
  *Later replaced, in whole or in part: [PSells builds its own nginx image](#psells-builds-its-own-nginx-image).*

- <a id="a-wrong-record-is-corrected-and-the-correction-is"></a>**A wrong record is corrected, and the correction is kept.** "History stays
  fixed" means a record's figures are never rewritten by something else: a
  product edit never touches a past sale, and a sale's partner cut is frozen
  when it sells. It never meant a typo had to stay forever. So a sale, return
  or payment can be edited, for a mistake in it, or deleted, for one that
  should never exist, and the rule is kept in three ways. A correction changes
  only that record, and only what it was entered with: a sale's date,
  quantity and price, never its product or its frozen per-unit cut, so its
  partner cut is still the quantity times the cut agreed at the time; a
  return's date, quantity and notes, never its product; a payment's date,
  amount and notes. Moving a record to another product is a delete and a new
  entry. Every correction writes the whole record before, and after for an
  edit, to a corrections table in the same transaction, so the figures are
  corrected and what they were is still known. And that table only grows: a
  trigger refuses any change to it. The alternatives were delete-and-re-enter
  only, which would have re-frozen a sale's cut at today's share, and keeping
  no record of the change, which would have left the daily backup as the only
  trace.

- <a id="only-the-demo-is-watched"></a>**Only the demo is watched.** The real business's records and activity never
  leave the Mac, and even a request log carries paths, record ids and timing
  about the business. The Mac keeps its backup check.
  *Later replaced, in whole or in part: [The Mac says when a job fails](#the-mac-says-when-a-job-fails), [A certificate is warned about while it can still be renewed](#a-certificate-is-warned-about-while-it-can-be-renewed).*

- <a id="two-slis-one-from-each-side"></a>**Two SLIs, one from each side.** Availability is measured from outside, as a
  visitor meets the site: 99.5% of checks of the login page pass over seven
  days. Latency is measured from inside, from every request nginx answers: 99%
  in under 500 ms. One that only the outside could see and one that only the
  server could; the stricter 99.9% was turned down because one small server
  with deploys would miss it.

- <a id="one-alert-on-the-symptom"></a>**One alert, on the symptom.** It fires when the site is down for visitors,
  not on a cause such as memory, and by email, which needs nothing new. No data
  alerts too, because silence is not health. Burn-rate alerting on the error
  budget was turned down for now as harder to explain and to prove.

- <a id="the-failure-was-planned-real-and-written-up-as"></a>**The failure was planned, real and written up as if it were not.** The
  demo's database was stopped for fifteen minutes. A database stop was chosen
  over stopping the app, whose cause is obvious at once, and over exhausting
  memory, which could have taken the way into the server down with it. The
  postmortem is in `postmortems/`.

- <a id="psells-builds-its-own-nginx-image"></a>**PSells builds its own nginx image.** On 7 October 2026 nginx's image failed
  the scan on a second flaw, in zlib, after the pcre2 one, and nginx had not
  rebuilt its images in three weeks, though Alpine already had both fixes and
  OpenSSL's. Rather than collect dated exceptions for someone else's schedule,
  `nginx/Dockerfile` builds on the pinned official image and upgrades those
  packages only, and CI builds, scans and publishes it beside the app's image,
  in the same package under `nginx-<commit>`, so nothing new had to be made
  public or granted. The server runs it by digest as it runs the app, and both
  nginx exceptions are gone. The zlib exception stood for one deploy, while
  this was built. The agent kept its exception, since PSells does not build
  it, until Alloy v1.21.1 shipped the fixes on 21 October 2026 and the
  exception was deleted: no image is scanned with one now.

- <a id="kubernetes-runs-on-the-mac-with-kind-and-the"></a>**Kubernetes runs on the Mac, with kind, and the sample records only.**
  Nothing is ever paid for, so not EKS; kind is a real cluster in Docker
  containers, the same on the Mac and in CI, created and deleted in seconds.
  It never holds the real records: those stay in the Compose stack, which is
  what the business runs on, and the cluster has its own database built from
  `schema.sql` and the seed. It answers on `127.0.0.1:9443`, so it can never
  collide with the real stack on 443.

- <a id="nginx-and-the-app-share-one-pod"></a>**nginx and the app share one pod.** The app trusts forwarded headers from
  nginx's one fixed address only; in a pod the two share a network, so that address is `127.0.0.1` and fixed by construction, where a
  separate nginx Deployment would reach the app from addresses that change
  with every restart. uvicorn listens on the pod's loopback only, so nothing
  else in the cluster can reach the app past nginx. nginx stays rather than
  an Ingress controller, because it carries PSells' headers, limits and name
  rules, which an Ingress would have to restate. A host alias maps `app` to
  the loopback, so nginx's snippet is the same file in Compose, on the server
  and in the pod.

- <a id="a-real-cluster-in-ci-and-deploy-waits-for"></a>**A real cluster in CI, and Deploy waits for it.** Every push builds the
  cluster from nothing with `up.sh` and a throwaway CA and checks it as a
  browser would, so a manifest that only looks right fails before it ships.
  kind is the release binary checked against a hash written in the workflow,
  rather than a community action, so no third-party code runs. A pod is ready
  a moment before its Service routes to it, so CI first waits, up to twenty
  seconds, until anything answers, then asks each question once. curl's own
  `--retry` was used at first and dropped: it also retries a 503 or a 504,
  which are answers to report, not to wait out.

- <a id="the-etl-reads-as-a-read-only-role"></a>**The ETL reads as a read-only role.** `psells_etl` can SELECT the four
  business tables and the products view, which is what psells' own readers
  use, and nothing else: not the login's tables, not the corrections log, no
  write. Its transactions are read-only by default, and the grants stop a
  write even when that is switched off, so a bug or a compromised package in
  the analytics image cannot change a record. It cost one change to the real
  database, a role and its grants, made after a backup.

- <a id="the-etl-asks-psells-for-every-figure"></a>**The ETL asks psells for every figure.** It reads through psells' own
  readers, never its own SQL against the business tables, and works out no
  business figure, so the warehouse cannot hold a second version of a rule.
  It reads in one repeatable-read snapshot, so the rows and the totals come
  from the same moment, and it commits only if the warehouse adds up to all
  nine of the dashboard's figures. The sums it checks with are a comparison,
  never a figure the warehouse serves.

- <a id="the-analysis-is-shown-on-a-page-in-psells"></a>**The analysis is shown on a page in PSells, not in Power BI.** The plan
  had a Power BI dashboard, but Power BI Desktop does not run on a Mac, and a
  page in PSells can be seen on the demonstration. No page runs scripts, so
  its charts will be SVG drawn on the server.

- <a id="each-analytics-figure-is-worked-out-once-in-a"></a>**Each analytics figure is worked out once, in a warehouse view.** Margin,
  sell-through, shares and ranks are new figures psells has no answer for, so
  `analytics/views.sql` is their one implementation, and whatever shows them
  reads the views and works out nothing. A view that needs one of psells'
  own rules, such as whether a product is in stock, takes psells' answer,
  carried in by the ETL, rather than restating it in SQL.

- <a id="margin-is-summed-profit-over-summed-revenue-sell-through"></a>**Margin is summed profit over summed revenue; sell-through is units sold
  over units received.** A month's or a category's margin is its total
  profit over its total revenue, never an average of each sale's, which
  would weigh a small sale like a large one. A unit returned to the partner
  counts as not sold, the usual retail meaning. Ratios are left as unrounded
  fractions and are empty where there is nothing to divide by; rounding is
  for whatever displays them.

- <a id="the-style-block-and-its-hash-are-checked-where"></a>**The style block and its hash are checked where they meet.** The block is in
  the app's image and its hash in nginx's files, which ship separately: the
  demo's deploy brings both together, the Mac needs the app's rebuild followed
  by a reload of the proxy, and the cluster's pinned image fell behind the
  repository's nginx files without any status code changing. The Kubernetes
  workflow now hashes the served block and compares it with the policy.

- <a id="the-sample-data-is-generated-by-the-applications-rules"></a>**The sample data is generated, by the application's rules.** A business big
  enough for the charts, 80 products and a year of sales, is too much to
  write by hand correctly. `sample_data/generate_seed.py` writes it from a
  fixed random seed, so it is the same every time; it checks each product
  with psells' own rules and takes each sale's cut from psells' own function,
  so the invented records cannot break a rule the real ones must keep, and a
  test fails if the file is ever edited by hand. Its tests state what the
  seed must show as properties rather than naming its rows.

- <a id="a-runbook-procedure-is-tried-before-it-is-written-down"></a>**A runbook procedure is tried before it is written down.** A procedure nobody has followed tends to be wrong in the step that matters.
  Every one that can be tried safely was followed on the sample stack or a
  throwaway project first, and each says whether and how. Following README's
  restore that way found it broken on a new stack: the database was not
  empty, since its first start builds the tables, and the dump carried grants
  to a role a new server lacks. The restore now empties the database, goes in
  without grants in one transaction, and makes the role again. Rotating a
  read-only role's password, tried the same way, showed that the role's script
  takes its grants away until the next build, so the procedure rebuilds at
  once.

- <a id="decisions-keep-their-order-with-an-index-by-area"></a>**Decisions keep their order, with an index by area.** DECISIONS.md is kept in the order the decisions were made, because the
  reasoning often depends on what came before, and an index by area at the
  top links to each one. A decision later replaced is not rewritten but ends
  with a line linking to what replaced it. A test fails if a decision is
  missing from the index or a link lands nowhere.

- <a id="each-backup-leaves-the-mac-encrypted-and-proved"></a>**Each backup leaves the Mac, encrypted, and is proved.** Every copy of the real records was on
  the Mac's own disk, so one lost or broken Mac would have lost the
  business. Each morning's proved dump and its configuration now go to iCloud
  Drive as one archive encrypted with age, so iCloud only ever holds
  ciphertext. The Mac keeps only the public key, which can lock and not
  unlock. The private key is in the Keychain, so each copy is decrypted the
  morning it is made and compared byte for byte with the original before it
  takes its name, and in a password manager, so a lost Mac loses nothing.
  A copy that fails the comparison is never kept, and the backup reports it.
  macOS lets a job launchd starts write, read and remove a named file in
  iCloud Drive but not list the folder, so the clean-up that searched it for
  month-old copies failed every scheduled run from 13 October 2026, after
  the copy itself was made, while runs by hand from the Terminal passed. Old
  copies are now removed by exact name with the copy on the Mac they match,
  which needs no new permission; giving bash Full Disk Access was turned
  down, since every bash script would get it.

- <a id="the-mac-says-when-a-job-fails"></a>**The Mac says when a job fails.** Nothing watches the Mac, so a backup that stopped working
  would be found only on the day it was needed. Each background job shows a
  macOS notification, with a sound and its reason, when it fails; the hourly
  refresh shows one only on its first failure after a run that worked, so a
  night with Docker stopped is one notification. The message reaches
  AppleScript as an argument, never as part of the script, and a notification
  that cannot be shown never changes how the job fails. It carries a reason,
  never a figure.

- <a id="a-certificate-is-warned-about-while-it-can-be-renewed"></a>**A certificate is warned about while it can still be renewed.** Each morning's backup
  checks the Mac's certificate, the cluster's and the CA, and notifies a month
  before one ends, every morning until it is renewed, naming the command. The
  CA is warned about earlier, 30 days before it has 397 days left, because
  from then on make-certificate.sh refuses to sign a certificate that would
  outlive it; a warning a month before the CA's own end would have come a year
  after renewals began to fail. Like make-certificate.sh, the check reads what
  OpenSSL prints rather than its exit status, and uses OpenSSL rather than the
  LibreSSL macOS puts first on launchd's path. A warning never fails the
  backup.

- <a id="the-app-has-a-fixed-address-too"></a>**The app has a fixed address too.** nginx looks up the app's address once, when it
  starts. The app's address was Docker's choice, so an app rebuilt on its
  own could come back on another, and every page was a 502 until nginx
  restarted. Compose restarts nginx after an "up" that names it, which the
  runbook's rebuild of the app alone does not, and it had worked only
  because Docker had handed back the same address. The app now has a fixed
  address beside nginx's, outside the range Docker hands out, and a test
  holds it there. Having nginx look the name up on every request was turned
  down: it changes how each request is proxied, and the cluster would need a
  different setting.

- <a id="the-demos-login-is-public-and-its-records-reset-nightly"></a>**The demo's login is public, and its records are put back every night.** A
  demonstration nobody can log in to shows a login page and nothing else. Its
  username and password are published, so anyone can use every page,
  including adding, editing and deleting the invented records, and each
  night a timer empties the records and the corrections log and loads the
  seed again, in one transaction that keeps the login. The corrections go
  with the records they describe, whose ids the seed hands out again. The
  password can be changed only on the server, never from the web, and the
  script refuses to run beside the real configuration. Turned down: a demo
  with no login, which would need a switch in the one check every route
  passes, a switch that set on the Mac would open the real business; and a
  read-only account, a new kind of account in every write route. The cost is
  that, until the night, what one visitor writes is seen by the next. Every
  page of the demo says so, from a setting only the server's
  compose.aws.yaml makes.

- <a id="psells-is-not-an-installable-app"></a>**PSells is not an installable app.** It was made one
  on 13 October 2026, in five commits: an icon from the logo, a web app
  manifest and iPhone tags served by nginx before the login, a service worker
  that showed an offline page and never a stored one, and Playwright tests
  on an emulated iPhone and Android phone in the Kubernetes check. Pierre
  then had it taken out, the same day, before the demo ever served it: a
  phone can reach only the demo, the Mac's Dock works from Safari without
  any of it, and push notifications would wait for private access to the
  Mac. Reverting it kept the security policy allowing no script at all. The
  work is in git, from dab119f to 594e0aa, should it be wanted again.
  *Later replaced, in whole or in part: [Other devices reach the Mac through Tailscale, not the Wi-Fi](#other-devices-reach-the-mac-through-tailscale-not-the-wi-fi).*

- <a id="other-devices-reach-the-mac-through-tailscale-not-the-wi-fi"></a>**Other devices reach the Mac through Tailscale, not the Wi-Fi.** Pierre's
  brother joined the business, working from his own MacBook and iPhone, and
  Pierre wanted to upload photos from his phone. Answering on the home Wi-Fi
  for those devices alone was the first plan, and could not work: behind
  Docker Desktop nginx sees every connection as coming from Docker's own
  address, so it cannot tell one device from another, and on any other
  network the laptop joined, a café's included, the login page would answer
  everyone there. Tailscale lets in only the tailnet's members, at home or
  away, with a Let's Encrypt certificate for the Mac's private ts.net name,
  so no new certificate authority is installed anywhere. `tailscale serve`
  ends HTTPS and passes each request to nginx on 127.0.0.1:8444, which
  answers only a ts.net name, by pattern so the private name stays out of the
  repository, and refuses any other with 421, keeping DNS rebinding closed.
  The same headers, login limit and login apply. Tailscale listens on 443 on
  every address, so PSells now also claims ::1:443 and ::1:80, which browsers
  try first for psells.localhost. Each person signs in with their own
  Tailscale account; PSells keeps one shared login. Everyone depends on the
  Mac being on.

- <a id="the-home-screen-icon-is-served-the-app-is-not"></a>**The home-screen icon is served; the app is not.** With the
  Mac's other devices reaching PSells through Tailscale, its address is
  saved to iPhones' home screens, and Safari asks for /apple-touch-icon.png
  at the site's root, without a session. nginx serves that one file, the
  logo's monogram from the reverted app work, under its two names, before
  the login, on every server that serves PSells. No manifest and no service
  worker: the security policy still allows no script at all.

- <a id="categories-and-conditions-are-lists-to-choose-from"></a>**Categories and conditions are lists to choose from.** With two
  people entering items, one category spelled two ways would split every
  count and chart in the analytics. Each list is a table of names, and a
  product keeps the name, with a foreign key on it: a name not on the list
  is refused by the database, whatever wrote it, and ON UPDATE CASCADE
  carries a rename to every product. A name keeps a product's rows readable
  without a join, as before. A value in use cannot be deleted; it is hidden
  instead, kept for its products and their history and not offered for a
  new item. A new name differing from one already there only in capitals is
  refused as the misspelling it most likely is. Conditions became Brand new, Open box, Like new, Used and
  Damaged, the free-typed ones mapped onto them by migration 0003, which
  also hid every category with nothing in stock, chosen by query so no real
  category is named in the repository. After that, hiding is by hand: a
  category never hides itself on running out. The two listing templates,
  Facebook and Instagram, are kept in the database too and are empty in the
  repository, so their pickup areas and hashtags stay out of it. A template
  using a placeholder PSells cannot fill is refused when saved, not found
  later in a listing.

- <a id="an-item-arrives-before-it-is-researched-and-its-stage-is-worked-out"></a>**An item arrives before it is researched, and its stage is worked out.**
  Pierre's brother takes items in and researches them; Pierre photographs
  and lists them. So an item's condition, retail price and listed price may
  be empty until someone fills them in. Its stage (Received, Researched,
  Photographed, Listed, then Sold or Returned) is worked out from what it
  has, the furthest reached winning, and never stored, for the same reason
  why a product ran out is not: a stored stage can disagree with the facts.
  Every existing product has a listed price, so each lands in Listed or Sold
  with nothing added. A sale freezes the partner's cut, and without a retail
  price a percentage cut is unknown, so a sale is refused until the retail
  price or a fixed payout is entered, rather than freezing a guess. The
  dates an item arrived and was first listed are stored, being facts nobody
  could work out later; products from before have no arrival date. Every
  save raises the product's version, so that a save made from a page opened
  before someone else's is refused: the edit page carries the version it
  was opened at, the terminal keeps the one it printed, and the UPDATE
  itself compares it, so nothing can slip in between a check and the
  write. Refused, the page shows the item as it now is, and the change is
  made again from that; nothing is merged, since two people's edits of one
  field cannot be merged by rule. A listed item's Edit page shows its listing text,
  filled in by psells from the platform's template: Facebook for every
  listed item, Instagram once "Posted on Instagram" is ticked, which is how
  PSells records that it went there too. A line whose placeholder has
  nothing to say is left out rather than posted half empty: the retail
  price when it is unknown or the item is discontinued at retail, and the
  condition or the details when there are none. With more than one unit in
  stock, "Multiple quantities available" follows the price's line. The text
  sits in a read-only box, to be selected and copied, since no page runs a
  script that could copy it. How long an item has waited is worked out from its
  two stored dates: since it was listed, for a listed item, and since it
  arrived otherwise (until 8 December 2026: see "An item waits from its
  listing"), counted by the database's date, the one the dates are
  stamped with, so two clocks are never mixed. Items from before the
  workflow have neither date; they wait "Unknown" and come first, being the
  oldest. A listed item waiting at least stale_listing_days, a figure in
  the ignored configuration file like the profit minimum, is flagged "Not
  selling" in the pipeline and the inventory; with none set nothing is. Each
  item's Edit page links to a search for its name on the Canadian Amazon,
  Best Buy and Walmart sites and on Facebook Marketplace, where the retail
  and Marketplace prices are looked up; the name is quoted into each
  address, so nothing in it can change the search. The sample business ends with
  seven invented items across the workflow, with placeholder photos, their
  dates written as days before the day the seed is loaded, so the demo looks
  the same after every nightly reset; the older invented products have no
  dates, like the real ones from before the workflow. What is not known yet reads "Not
  yet" on the pages and in the terminal, and null in the API, never 0. The
  terminal application prints the Marketplace price, the listing details
  and whether the item is also on Instagram, and the API serves all three,
  but the terminal's edit does not ask for them, so an edit made there keeps
  them as stored rather than emptying research done on the pages. Asking
  would add three questions to every edit in a tool the pages have
  replaced for this work. Whether an item is worth listing is
  worked out too: the profit is the Marketplace price less the partner
  payout, and under the minimum set in the configuration file the item is
  flagged "Not worth listing", never hidden or refused, since it may be
  listed anyway. The minimum is a business figure, so it sits in the
  ignored configuration file beside the partner rate; with none set nothing
  is flagged, and an item whose profit is not known yet is never flagged. The
  pipeline page counts products, not units, at each stage, and lists only
  the four stages still being worked on; sold and returned items are
  counted there and listed on the out-of-stock page, which already shows
  them.
  *Later replaced, in part: [An item is listed when Pierre says so](#an-item-is-listed-when-pierre-says-so), and [One Items page replaces four lists](#one-items-page-replaces-four-lists).*

- <a id="photos-are-files-kept-without-their-metadata"></a>**Photos are files, kept without their metadata.**
  Each item's photos are files in their own Docker volume beside the
  database's, with a row each in `photos`, rather than in the database,
  which would make every backup and restore carry them. An upload is never
  kept as sent: Pillow turns it the right way up, shrinks it to 1600 pixels
  on its long side and writes it again as a JPEG with no EXIF, XMP or
  comments, so the location a phone records never reaches the disk. JPEG
  and PNG only: an iPhone converts its HEIC photos when Safari uploads them,
  and reading HEIC directly would take a second image library to keep
  patched. Up to ten photos of 25 MB each per upload, chosen by Pierre; one
  bad photo keeps none of them. nginx allows that larger body on the upload
  address alone, every other request staying at 64k, and the page security
  policy now allows images from PSells itself and nowhere else. Photos are
  served behind the login like every page. A product with photos is
  deleted only once its photos are, one by one, so deleting a product never
  quietly deletes files. Pillow was pinned at 12.3.0 rather than 13.0.0,
  then two days old; within a week some thirty flaws were published against
  12.3.0, several reachable from opening an uploaded file, and it moved to
  13.0.0 at once. Since then only Pillow's JPEG and PNG readers ever see an
  upload, so a flaw in one of the dozens of other formats it reads cannot be
  reached from the page. The daily backup archives the photos after the database:
  every photo the database records must be in the archive, and a new
  archive is kept, and encrypted into iCloud, only when the photos changed,
  since a stored photo never changes; otherwise thirty identical copies of
  every photo would pile up in both places. The newest archive is kept
  however old. An archive whose iCloud copy fails is not kept, so the next
  morning makes and sends it again. Each photo downloads on its own, and all of an
  item's as one zip, for whoever posts the listing from another computer.
  A download is named by the item's id and the photo's place
  (psells-12-3.jpg), never by the uploader's file name or the item's name,
  so nothing typed reaches a header or someone's disk; the zip stores the
  JPEGs as they are rather than compressing them again. On the demo, whose
  login is public and whose server has 1 GiB, an upload carries at most
  three photos of 8 MB each; nginx's limit sits in each site's folder
  (photo-limit.conf), since it takes no variable, and a test holds each to
  what the app accepts. The nightly reset deletes the photos visitors
  uploaded, so a stranger's photo never outlives the night.

- <a id="psells-is-kept-not-grown-maintenance-from-22-october-2026"></a>**PSells is kept, not grown: maintenance from 22 October 2026.**
  After Phase 15 Pierre wanted to come back only to add or change something,
  or when something breaks. So nothing is left on a schedule for him: the
  monitoring agent moved to Alloy v1.21.1, which passes the scan with no
  exception, so no exception can expire; Dependabot runs monthly and proposes
  patch releases only, a new minor or major version being a change made on
  purpose, while the weekly scans still fail and email on any flaw with a
  fix; and the demo ends with AWS's free plan, about 27 March 2027, the
  morning backup notifying him from 1 March with the shutdown in the
  runbook. What remains to call him back is listed in the runbook, "When
  something calls you back". The choices Claude made while building Phase 15
  without stopping to ask were listed for him and accepted.
  *Later replaced, in whole or in part: [The agent's scan does not hold back a deploy](#the-agents-scan-does-not-hold-back-a-deploy), [One dated scan exception, for a Python flaw no release fixes yet](#one-dated-scan-exception-for-a-python-flaw-no-release-fixes-yet).*

- <a id="an-item-is-listed-when-pierre-says-so"></a>**An item is listed when Pierre says so.**
  Using PSells, Pierre wanted the pipeline to say what he has to do next:
  every item missing information together, every item waiting only for its
  photos together, then those ready to post. So the stages became In
  progress, Needs photos, Ready to list and Listed, and an item is Listed
  when he ticks Listed on its page, not when it gets a listed price, which is
  now part of what it needs before it is ready. The listing date is the
  tick's, so "Not selling" counts from the day it was posted, and unticking
  clears it, so an item taken down and posted again counts afresh. Listed is
  ticked only once nothing is missing and the photos are in; the database
  holds that a listed item has a price. Old stock is not asked for photos:
  migration 0004 counted every existing product as photographed and ticked
  every one with a listed price, so only items added from then on need
  photos. The stages are still worked out, never stored; what is stored are
  the two facts they rest on, the tick and whether photos are required. The
  add form takes photos with the item, both kept in one transaction so a
  photo refused leaves no item behind, and opens the new item's page, where
  its photos and listing are, rather than the inventory; nginx's larger
  upload limit covers the add form's address too. A Price drops page lists
  the listed items that have sat long enough to count as not selling, and
  the older ones with no listing date, which are the oldest. Each shows its
  break-even price, the partner's cut, below which a sale loses money, and
  its room, the listed price less that, most room first; only items with
  more room than a figure Pierre sets in the configuration file
  (price_drop_minimum_room_cents) are listed. It began with the minimum
  profit added to the cut, and Pierre chose break-even with a room of his
  own instead. It shows and never changes a price: a drop is made on the
  item's page, as any edit. Each row has a Reviewed button, and a listed
  item's change of price counts as one: either takes the item off the list
  until it has gone stale_listing_days again without selling, so a price
  just dropped gets its chance and a price kept is looked at again later
  rather than never. The date is stored (price_reviewed_on, migration
  0005), being a fact nobody could work out later. To match a shelf item to
  its record, Pierre writes the PSells ID on it; a Go to ID box beside the
  inventory's search opens exactly that product, in stock or not, since the
  name search would list every name containing the digits. QR labels were
  offered and declined for now. An edit opened from Price drops returns
  there when saved or cancelled, by a fixed word in its address
  (?back=price-drops) that can name no other page. The sales history puts
  the partner's cut right after the quantity, so a screenshot of its first
  five columns shows the partner what they are owed and nothing of the
  prices. The
  add and edit forms have a Generate listing button beside the saving one:
  with no script on the page it cannot wait for the fields to fill, so it
  is always there, and pressing it shows the listing the typed text would
  make, or what is still missing, saving nothing. The saving button comes
  first, so Enter in a field still saves. The analytics page shows
  what Pierre steers by: units sold and units in stock rather than how many
  came in, so no sell-through; categories ranked and drawn by profit, with
  their share of it; profit so far beside revenue so far; and nothing for a
  category or product that has not sold. The views still carry sell-through
  and every product; only what the page reads changed, and the running
  profit total is one more column of the monthly view. With more pages
  the menu was crowded, so it became three drop-down menus, Products, Sales
  and Payments, made with HTML's own details element so they open with no
  script, beside Analytics, an Add product button and a gear for Settings;
  it is pinned to the top of the window. The PSells name and logging in
  open a Home page of what needs doing and how the month stands, every
  figure from psells.home_summary. On the product form a box that applies
  to one choice only (the retail price, the partner percentage, the fixed
  amount) is hidden until that choice is made, by CSS's :has(), again with
  no script: a browser without :has() shows them all, and a box with a
  problem is never hidden.
  *This replaces the stages of "An item arrives before it is researched".*
  *Later replaced, in part: [One Items page replaces four lists](#one-items-page-replaces-four-lists).*
  *Later replaced, in whole or in part: [The Price drops and Partner share review lists are removed](#the-review-lists-are-removed).*

- <a id="the-agents-scan-does-not-hold-back-a-deploy"></a>**The agent's scan does not hold back a deploy.**
  On 11 November 2026 the weekly scan of Alloy v1.21.1 found a critical flaw,
  and v1.21.3, Grafana's newest release, still had high ones with fixes.
  The scan was a job in `image.yml`, and the deploy waits for every check, so
  no PSells change could have reached the demo until Grafana shipped a clean
  release. Pierre chose to move the scan into its own workflow, `agent.yml`,
  which the deploy does not wait for, rather than list exceptions again: it
  still fails, and GitHub still emails, every week until a clean Alloy is
  pinned. The server ran v1.21.3 meanwhile, the least flawed release there
  was, until v1.22.0, clean, was pinned on 17 November 2026. The same day the backup began running at login as well as at 09:00,
  once a day, after five mornings were missed by a Mac shut down at night and
  started after nine; and an iCloud copy the scheduled job may not remove,
  one a run by hand made, is kept on a list for the next run by hand instead
  of failing the backup.

- <a id="the-profit-is-at-the-listed-price-and-an-edit-stays-on-its-item"></a>**The profit is at the listed price, and an edit stays on its item.**
  On 27 November 2026 Pierre found the profit at the Marketplace price no
  use once an item has its price, and the Marketplace price a chore when
  he had not looked one up. So the profit on an item's page, and the
  "Not worth listing" flag on every page, are now the listed price less
  the partner payout, and the Marketplace price is optional: it no longer
  holds an item In progress or stops Listed being ticked. Asked, he chose
  the flag to show everywhere, on items already listed too (45 of them
  that day), as a reminder of what earns little. The same day the Edit
  page stopped losing work: its photos had their own upload form, which
  threw away whatever was typed and not saved, so the photo picker moved
  into the Edit form and Save changes keeps the fields and the photos
  together or not at all, the photos first so that Listed can be ticked
  in the same save; and saving stays on the item's page, saying Saved,
  rather than going to the inventory, except from Price drops, which it
  still returns to.
  *Later replaced, in part: [An item opened from Items goes back to its view](#an-item-opened-from-items-goes-back-to-its-view).*

- <a id="one-dated-scan-exception-for-a-python-flaw-no-release-fixes-yet"></a>**One dated scan exception, for a Python flaw no release fixes yet.**
  On 27 November 2026 the scan found five critical flaws in nginx 1.30.6,
  fixed in 1.30.7, and a high one in glibc, fixed in Debian; both were
  moved to the same day. But one high flaw remained in Python 3.14.10
  itself, CVE-2026-119170, fixed in a 3.14.11 that Python had not
  released, and while the scan failed no deploy could reach the demo, which
  is on the internet and was still serving the flawed nginx. Pierre chose a
  single dated exception over pausing the demo or leaving it: that one CVE,
  in that one package and version, skipped by the app job's failing scan
  only, in `.github/grype-exceptions.yaml`, with an expiry of 31 December
  2026 that both a step in `image.yml` and a test enforce. A test also
  fails as soon as either Dockerfile moves off 3.14.10, so the exception
  leaves in the commit that brings 3.14.11. The listing step still prints
  the flaw every run.
  *Ended on 17 December 2026: both Dockerfiles moved to Python 3.14.11, which fixes it, and the exceptions file and its expiry step went with it; no scan skips anything now.*

- <a id="the-public-website-gets-a-snapshot-of-ten-fields-pushed-from"></a>**The public website gets a snapshot of ten fields, pushed from the Mac.**
  On 27 November 2026 PSells began sending the public website the items
  chosen for it, by the sync contract kept outside this repository. The
  Mac pushes, the site never pulls, so nothing new answers on the Mac.
  Each send is the full list, which the site makes itself match, so a
  repeat changes nothing and a lost one is mended by the next. An item
  goes when Post on website is ticked (unticked for every item to begin
  with), it is listed, a unit is available and it has a photo. Its ten
  fields are named in one tuple, and a new one is added there on purpose
  or not at all. Pierre chose: a retail price of a product discontinued
  at retail goes as null, since its stored 0 means none; an item the site
  would refuse is left out and named on Home rather than stopping every
  other change; changes are noticed by a poll every 30 seconds, which
  catches the pages, the API and the terminal alike, with a send every 15
  minutes anyway as a heartbeat. It runs only where `SITE_URL` and
  `SYNC_SECRET` are both set in `.env`, never on the demo, whose deploy
  does not name the service and whose `PSELLS_DEMO=1` refuses it anyway.

- <a id="the-sync-reads-as-a-role-that-sees-only-the-website"></a>**The sync reads as a role that sees only the website columns.**
  The sync is the one part of PSells that talks to the internet, so it is
  a container of its own (`compose.website.yaml`) reading as
  `psells_website`, which Pierre chose over the owner login. The role is
  granted eleven columns of `products_view` and four of `photos`, and its
  own status row; `SELECT *` is refused. So a bug or a compromised package
  in the sync cannot read a note or a partner figure, or change a record.
  The secret travels in the Authorization header only, redirects are not
  followed, and only the site's error code is recorded.

- <a id="a-retry-sends-the-data-as-it-is-then-and-one"></a>**A retry sends the data as it is then, and one sync runs at a time.**
  A 500 is retried after 30 seconds, 2 minutes and 10 minutes, and an item
  sold during that wait must not be put back by the retry. So every send
  after the first is built again from the database, the one after a 409's
  photo uploads too, though the contract says the same snapshot: a 409
  changes nothing on the site, so a newer one is safe. A 400 is not sent
  again until the snapshot changes, and a 401 not until the heartbeat, so
  a wrong secret never loops. A lock in the process and a PostgreSQL
  advisory lock across processes keep it to one sync at a time.

- <a id="a-deploy-applies-each-migration-before-the-new-app-starts"></a>**A deploy applies each migration before the new app starts.**
  The demo deploys on every push, and its deploy loaded `schema.sql` only
  into an empty database, so pushing migration 0006 would have run code
  ahead of its tables. From 27 November 2026 `deploy.sh` checks, for each
  migration from 0006 on, whether what it makes is there, and applies the
  file in one transaction if not, before the new app starts; a failure
  keeps nothing and stops the deploy with the old app serving. A probe
  per migration was chosen over a table of applied files, which would
  itself need a migration. It relies on a migration only adding, so the
  old app survives it; and a test fails when a migration has no line in
  the deploy. The Mac's are still applied by hand, after a backup.

- <a id="one-items-page-replaces-four-lists"></a>**One Items page replaces four lists.**
  In stock, Pipeline, Out of stock and Price drops each showed part of the
  same items, with a search of their own and a Go to ID box beside one. On
  28 November 2026 they became one page, /items, with one search box and
  filters for stage, stock, channel, category and condition, a sort, and
  quick views with their counts. The filters are a plain GET form, so a
  view is an address to bookmark and the page needs no script. With
  nothing asked it lists the items in stock, as the old main list did; any
  search or filter drops that default, which Pierre chose so that a search
  finds a sold item. A bare ID in the search opens the item, in place of
  the Go to ID box. Every filter is a question a psells function already
  answered (product_stage, price_drops, waiting), gathered in
  psells.items, so the page only formats. The old addresses redirect to
  the matching view with a 302, not a 301, which a browser keeps for good.
  The On Instagram, not website view says why each item is not on the website
  by psells.website_reasons, the four conditions of the sync's own query;
  the sync's query was left alone, and a test holds the two equal on all
  sixteen combinations and on the seed. A whole row opens its record, by a
  link stretched over it with CSS; Sell and Return moved to the item's
  page, and a record's Delete to its edit page, after its question. The
  all-time totals left the list for Analytics and the API.

- <a id="one-vocabulary-on-the-pages-items-partner-share"></a>**One vocabulary on the pages: Items, Partner share, Price.**
  The pages said product, item, cut, payout and listed price for three
  things. They now say Items, Partner share and Price; the database keeps
  its names, since renaming columns would change the API and the warehouse
  for no reader's benefit. psells' messages that the pages show say the
  same, so the command line does too: Pierre chose one wording over two.
  What an item still needs reads "retail, price", as the website's
  "Retail $X" does. Text only the command line prints was left alone. Each
  page leads with one short line, and its explanation is under How this
  works; tests hold each page to one line and keep the old words off it.

- <a id="a-style-change-that-spans-commits-keeps-the-running"></a>**A style change that spans commits keeps the running app's hash until the rebuild.**
  nginx rereads its headers whenever its container starts, a restart of
  the Mac for one, and that can come before the app is rebuilt. With only
  the new hash, every page would show unstyled until then. So while the
  Items work changed the style block over several commits, headers.conf
  listed the new hash first and the real app's running one second, and
  the test allowed one extra hash, never a keyword. At the rebuild nginx
  was reloaded onto both first, while the old app still matched, then the
  app was rebuilt, so no page was unstyled at any point; then the old hash
  came out and the test went back to one.

- <a id="an-item-opened-from-items-goes-back-to-its-view"></a>**An item opened from Items goes back to its view.**
  Using the Items page, Pierre lost his place every time he opened an
  item: a save stayed on the item, and anything else went to the default
  list. From 29 November 2026 a row's link carries its view (search,
  filters, sort, quick view) as ?back=, and every way out of the item
  (save, cancel, sell, return, delete) goes back to that view at the
  item's row, #item-ID, kept clear of the sticky headings. An item opened
  some other way still stays on its page when saved, as decided on 27
  November. Only the Items page's own filters with values they accept
  travel, rebuilt in a fixed order, and the way back is always /items, so
  the address cannot send anyone elsewhere; any ?back=, valid or not,
  means the item came from Items. At the same time, from real use: an
  item whose every unit went back to the partner is left out of every
  view, search and count unless Stage = Returned is picked, since it is
  done with, though its records are unchanged and its ID still opens it;
  and Post on website ticks, from the On Instagram, not website view, an item
  off the site only for want of its tick. On a narrow screen a row's
  button is under the name, as the table scrolls sideways there.

- <a id="an-item-waits-from-its-listing"></a>**An item waits from its listing; the off-the-website views show listed items.**
  From real use, 8 December 2026. Pierre wants Waiting to mean how long an
  item has been for sale, so it counts only from the day it was listed: an
  item In progress, Needing photos or Ready to list shows nothing there,
  rather than the days since it arrived. A listed item with no listing
  date still reads "Unknown". Waiting longest puts the listed items first,
  as before, then the items not listed, newest first; pipeline still orders
  each stage by arrival, which no page shows as a wait. Not selling and
  Price drops only ever looked at listed items, so they are unchanged. The
  On Instagram, not website view had shown sold and unlisted items too,
  which should not be on the website anyway; it, and a new Not on website
  view (the same without the Instagram condition, Pierre's choice over
  "ticked but not live" and "every item off the site"), now show Listed
  items only, with the reasons and the Post on website button in both.

- <a id="a-one-time-list-to-ask-for-a-lower-partner-share"></a>**A one-time list to ask the partner for a lower share.**
  From real use, 14 December 2026. Some items have been listed a long time
  and their price is already down to where Pierre makes little on them;
  the next step is asking the partner to take less so the price can drop
  further. The Partner share review view lists the listed items in stock
  whose partner share is known, with that share and the profit at the
  current price (listing_figures', so no figure is worked out twice),
  lowest profit first, so a price under the share comes first. Pierre has
  not decided what "low" means, so the cutoff,
  `partner_cut_review_profit_cents`, is optional in the config file like
  the other business figures; unset, every such item is listed, and the
  waiting time is not a condition. Mark reviewed, or a change of a listed
  item's partner share mode, percentage or amount, takes it off for good:
  a one-time list for now. A change of the default percentage in the
  config file is not a review of any one item, and neither is a change
  made while an item is not listed, as with a new price and Price drops.
  The date is stored (partner_cut_reviewed_on, migration 0007) rather than
  a tick, so "look again after so many days", which Pierre may want later,
  needs no second migration. The pages say partner share, never cut, as
  everywhere else; the code's names say cut.
  *Later replaced, in whole or in part: [The Price drops and Partner share review lists are removed](#the-review-lists-are-removed).*

- <a id="the-review-lists-are-removed"></a>**The Price drops and Partner share review lists are removed.**
  Pierre's call, 17 December 2026: he no longer wants either list. Their
  views, chips, Mark reviewed buttons and routes, the Home page's Price
  drops count, the old /price-drops address (now a 404) and the config
  readers for `price_drop_minimum_room_cents` and
  `partner_cut_review_profit_cents` are gone, and the Items page has no
  view filter left, so an old ?view= address shows the default list.
  `stale_listing_days` stays: Not selling still uses it. Of three options
  (hide the lists only; remove the code and keep the columns; remove the
  code and drop the columns), Pierre chose the second: price_reviewed_on
  and partner_cut_reviewed_on stay as they were, with their dates, so
  nothing is lost and bringing a list back needs no migration, but no save
  writes them any more, not even a new price or partner share on a listed
  item.

- <a id="an-item-can-be-kept-off-the-website-on-purpose"></a>**An item can be kept off the website on purpose.**
  From real use, 17 December 2026. Some items Pierre sells on Facebook
  only, never on Instagram or the website, and they sat on the Not on
  website list for good. Every row of the two off-the-website views now has
  Keep off website, which marks the item (keep_off_website, migration 0008)
  and takes it out of both views and their counts; it stays an item like
  any other everywhere else. Of three options (a keep-off flag whose undo is
  a tick on the item's page and which Post on website clears; the same flag
  with the two ticks independent; a Facebook-only channel tick), Pierre
  chose the first: the flag says what he means about the website without
  naming the place he sells it. The button also unticks Post on website, his
  choice too, so an item ticked but missing a photo cannot go live once the
  photo is added. Either way an item is never both, and a CHECK in the
  database holds that: put_on_website and a save with Post on website ticked
  clear the flag, and a save that ticks both posts it on the website.
