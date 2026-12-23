# Contributing

## Get started

Use Python 3.13 or newer and install the project dependencies from the
repository root:

```shell
python -m pip install -r requirements.txt
```

See the [README](README.md) for configuration, example input, and usage. Never
commit API keys, private waypoint data, or generated output containing private
locations. Use the checked-in example data or synthetic data in contributions.

## Make a change

1. Discuss substantial changes in an issue before starting work.
2. Create a branch for your change and keep the change focused.
3. Add or update unit tests for changed behavior. Mock external API calls.
4. Update the README when usage, configuration, or outputs change.
5. Run the tests from the repository root:

   ```shell
   python -m unittest discover -s tests -v
   ```

   The tests do not require API keys or network access.
6. Open a pull request targeting `develop` and describe the change and how you
   tested it. Reference the related issue when applicable.

Follow the Python conventions in [AGENTS.md](AGENTS.md). For security issues,
follow the [security policy](SECURITY.md) instead of opening a public issue.
