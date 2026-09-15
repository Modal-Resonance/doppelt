# General
- Do not go down to implementation until all my questions are answered. At the same time, do not 
  assume always that my questions deserve action. Sometimes I ask genuine questions. Assume that first,
  unless it is obvious from the context that it is a request for action. If you are unsure, ask me.
- After applying a change you suggested or planned, commit the changes with
git. If you find other changes not created by you, ask me what to do with those.
- If a bug or problem is presumed, always start by writing a test that will
reproduce the problem, inform me, then work on the fix. Never the other way around.
- Always run the tests after implementing anything.
- It's fine to create multiple classes in one file, especially if
  they are used only by that class
- Avoid shared mutable state at any cost
- Avoid using mutable collections
- Comment on any aspects that aren't obvious from the
  implementation, but are important to know when reading the code
- Always explain *why* with a comment on any setting or piece of code that is
  non-obvious or surprising (e.g. build flags, JVM options, workarounds)
- When reaching for a map, always ask yourself if a list would do instead. Lists
  keep the order of elements, which is often important, and leads to more predictable code 
  (e.g. two different runs will tend to produce the same output, which is something not crucial 
  but produces more friendly software). This is specially true for return values.

  A map is worth it when it holds a mapping that means something on its own, like the one from a
  key source kind (`env`, `file`, …) to its class, which replaces a long if/else when parsing. A
  map built only to find items in a list you already have (build an index, then look things up in
  it) is a search done in two steps, or an early optimization of a search that hasn't proven slow.
  It adds an extra structure, and often an extra function, for little gain. Search the list instead.
- When processing user-provided input (e.g. a list of columns from a config file), preserve and
  iterate in the order the user declared it, rather than an incidental order derived from a map
  or set built along the way. This keeps output and behavior predictable and tied to what the
  user actually wrote, even where the underlying collection would already happen to preserve
  order.
- Favor a "Functional Core, Imperative Shell", although in some places
  this must to be turned inside-out ("Imperative core, functional shell").
  This rule musn't be read as "do not use OOP, use functional programming only".
- Put module-level variables at the top of the module, after the imports, unless they refer to
  something defined later in the module. Within a class, put public and more important methods at
  the top, and private and less important methods at the bottom.
- A public module-level function is fine when it is well understood, documented and parametrized
  (it takes everything it needs as arguments). Don't make it private or move it into a class only
  because a single module uses it today.
- Before adding a method or a model, look for an existing one that does nearly the same thing and
  extend it instead. Use your judgement when to apply this.
- Compute a value once, where it's first needed, and pass it down. Prefer that over memoizing it
  or over optional attributes filled in later. Build objects whole, not in steps.
- Keep constructors light: they store what they're given. Database access, file reads, lookups
  and anything else that can fail belongs in a method that names the step, or in the caller,
  which passes in the result.
- Inline a private helper that has a single caller and only bundles values into a tuple for it.
- Don't add CLI options or parameters that aren't implemented or have no effect.

# Documentation
- Always document the public API of classes and methods with docstring comments.
  The comment must include descriptions of the parameters and return value, if any. Unless
  the parameters and return value meaning is obvious from the name and type.
  Always document private methods unless they are very simple and their meaning is obvious from the name and type.
  Use conventional Docstrings.
- Do not include distracting implementation details in the docstring. The audience of that 
  documentation are Doppelt users. One example of bad documentation:
  ```python
  """
  Args:
     rows: Sample due rows instead of just their count — `N` or `OFFSET,N`. Requires
            `dry_run`; parsed by `parse_rows_spec`.
  """
  ```
  "parsed by `parse_rows_spec`" is an implementation detail that is not relevant to the user. 
  It should be removed from the docstring.
  ```
- Write full, plain sentences, without the Claude-isms listed below.
- Say what a function does, not who calls it ("used by `update_due_rows`"), unless the caller
  explains a constraint that isn't obvious otherwise.
- Document the fields of a dataclass or model in an `Attributes:` section, unless their meaning is
  obvious from the name and type.
- After a refactor, check that the comments and docstrings around the changed code still
  describe it.
- Avoid section comments as much as possible. They usually mean the code is complex there, and
  architecturing the code better would be a better solution.
- Write the doc for the reader of the source code. Not for me, not for yourself. The reader 
of the code might not be fully acquainted with all the code and details.


# Claude-isms
Patterns to avoid in documentation and comments:
- ";". Most times it can be replaced with a new line or a comma.
- Em-dash asides and contrasts ("— not X").
- History ("mirrors the original loop", "no longer does X"). Describe the code as it is.
- Pointers to `plans/` or to AGENTS.md.
- Telegraphic shorthand ("dry-run only, no update lifecycle").

# Modelling
- When data is "exactly one of N kinds" (an action, a result, a strategy), model it as a real
  discriminated union/sum type — not a flat bag of optional fields with a validator policing
  mutual exclusion, and not several independent booleans/optionals that get inspected the same
  way in more than one place.
- Once something is modeled as a sum type, dispatch on it with `match`/`case`, not a chain of
  `isinstance` checks — the set of cases is visible at a glance and it reads the same whether
  there are 2 variants or 5. This is about dispatching on a closed union we defined; classifying
  values from an external, open type hierarchy (e.g. categorizing a reflected SQLAlchemy column
  type into "text"/"integer"/etc.) is a different situation and can stay as `isinstance` checks.
- Don't split a single user-ordered collection into several maps/lists grouped by category —
  downstream code loses the original order. Keep one ordered list of tagged entries and
  filter/`isinstance` it locally instead.
- Avoid "anemic models": while dataclasses or bags of fields are totally fine, sometimes
free floating methods that operate on those fields are better placed as methods on the model itself.
This doesn't mean "do not use bags of fields", but to have operations close to where they belong.
- If sibling models with a same parent have a common method but they require different parametrization,
_consider_ using constructor injection.
- Sometimes, associating free floating methods to a class (e.g. `@classmethod` or `@staticmethod`) can
improve discoverability and organization.

# Pydantic
- If a field's presence must be distinguished from its value being null, don't detect that via
  `model_fields_set` or similar reflection. Split into per-variant models so the field can be a
  required-but-nullable field (`x: T | None`, no default) on the variant that needs it — Pydantic
  then enforces "must be present, may be null" on its own.
- Parse, don't validate. When checking a value means parsing it, keep what the parser returns.

# Configuration
- Models parsed from the config file (`*Config`) live in `config.py`. The values they're parsed
  into (`RetentionRule`, `NotificationTiming`) stay in their own modules.
- In the config file, an id is only a way for one entry to point at another. Replace each id with
  the object it points at while loading the config, so that after loading, models hold the object
  itself and no code downstream needs to look it up. An unknown id then fails when the config is
  loaded, not later during execution.
- When a config entry is one of several kinds told apart by a field such as `type`, model it as a
  Pydantic discriminated union on that field. The YAML stays the same, each variant's own fields
  can be required, and no custom validator is needed. Pydantic already turns the string into the
  right class, so don't add a map from kind to class on top of it. Dispatch on the union with
  `match`.


# Testing
- Integration tests use Testcontainers, which needs a working
  Docker-API socket. Prefer Podman over Docker when both are available; only fall
  back to Docker if Podman isn't installed or its socket can't be reached.
- Podman doesn't expose a Docker-compatible socket by default. If Testcontainers
  fails to connect and Podman is installed, run
  `systemctl --user enable --now podman.socket` (one-time, persists across
  reboots) and ensure `DOCKER_HOST` points at it, e.g.
  `unix:///run/user/$(id -u)/podman/podman.sock`. No other Podman-specific
  configuration (ryuk env vars, API version pins) has been needed for the
  Python test suite.

# Naming
- Do not use abbreviations for variable and function names unless they are
widely recognized (e.g. id, url, i, j, k, idx, etc.). Prioritize readability
and clarity over brevity.
- Be aware of context when it comes to naming. For example: a class named `Key` is totally fine
  in a `Encryption` package, but it would be confusing in a `Database` package. In the latter case, a more specific name like 
  `EncryptionKey` would be better.
- Be hyper-consistent with naming, within a file and over different files.
- Use naming to show intention. For example, if you have `update_sql`, the result of applying that update
  should be `update_result`, or something similar that ties the two variables together. For example, `result`
  would be a bad name for the result of applying `update_sql`, because it doesn't show the connection between the two variables.
  This matters when the two are far apart or several similar values are in scope. A short generic name like
  `result` is fine when it's used right after the call that produced it.
- To name parameters, let the type help you in. For a function
`update_record(...)``, if a parameter has type `List[RowUpdate]`, the parameter
should be named `update` or `row_update` (or their plural counterparts), but not
`rows`, which is already implied by the type. `update` is also implied by the
type, but shows better the intention of the parameter of a function whose name
is `update_record` (e.g. that it is the parameter containing the update to the record).
- Method names should be descriptive, conventional and consistent. Favor action_object naming (e.g. `update_record`, `delete_user`, `get_user_by_id`).
- If variables are named after the type (e.g.: `retention` for `RetentionRule`), it is better to 
  use the full name (e.g.: `retention_rule` for `RetentionRule`).
- Name collections, and methods returning them, in plural (e.g. `plans`, `build_column_plans`), even when
  the type already says it's a list.
- Use one verb per concept across the codebase. The sanctioned verbs below grow as we settle on them:
  - `execute`: carry out a policy, or one of its steps, against the database (not `run`).
  - `reflect`: read a table's schema from the database (not `introspect` or `inspect`).
  - `build`: create something that didn't exist yet from its parts, such as a column plan from a
    column's config and the reflected column.
  - `resolve`: replace a reference, such as an id in the config file, with the object it points at.
  - `check`: verify that something holds, such as a config suiting the reflected column. It
    returns `None` or a value, and raises if the thing doesn't hold.
