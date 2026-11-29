# Contributing to PythonLab

1. Inspect the working tree and read [AGENTS.md](AGENTS.md) and the application's
   README.
2. Describe the behavior you intend to add or change and how you will verify it.
3. Set up the application's own virtual environment and install its development
   extras as documented. Run the app's tests and static checks from its directory.
4. Exercise the user-facing command and update examples, limitations, and design
   notes when behavior changes.
5. In a pull request, describe the change and its motivation. Report the checks
   you ran and any skipped or unavailable validation.

For a new application, use the next available zero-padded identifier and start
with the [application documentation template](templates/application/README.md).
Keep packaging, development dependencies, and validation scoped to the application.
Update the root catalog and CI when the application is ready to be exercised.
