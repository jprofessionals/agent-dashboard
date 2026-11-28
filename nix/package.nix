{ lib, buildPythonApplication, setuptools, python, websockets, caddy, systemd, nodejs, git
, sourceRevision ? null }:

buildPythonApplication {
  pname = "agent-dashboard";
  version = "0.2.0rc7";
  pyproject = true;
  src = lib.cleanSource ../.;
  build-system = [ setuptools ];
  dependencies = [ websockets ];
  # nodejs runs the Python/JS secret-pattern parity test and git the setup-diagnostics
  # tests; check-only, not runtime dependencies.
  nativeCheckInputs = [ caddy nodejs git ];
  # `agent-dashboard --version` prints this commit; only a clean flake build has one.
  postInstall = lib.optionalString (sourceRevision != null) ''
    printf '%s\n' ${sourceRevision} > $out/${python.sitePackages}/agent_dashboard/SOURCE_REVISION
  '';
  # Only the sharing helper needs these external tools. The dashboard itself
  # uses websockets only for the optional Codex wake-up path.
  postFixup = ''
    wrapProgram $out/bin/dashboard-share --prefix PATH : ${lib.makeBinPath [ caddy systemd ]}
  '';

  # Test the installed copy, not the source tree, so a web file left out of
  # the package fails the build instead of 404ing at runtime.
  preCheck = ''
    rm -rf agent_dashboard
  '';

  # The tests bind 127.0.0.1 on a random port,
  # which the Linux build sandbox allows.
  checkPhase = ''
    runHook preCheck
    AGENT_DASHBOARD_INSTALLED_CLI=$out/bin/agent-dashboard \
      ${python.interpreter} -m unittest discover -s tests -t . -v
    runHook postCheck
  '';

  meta = {
    description = "Live local dashboards for long agent sessions, with replies";
    license = lib.licenses.mit;
    mainProgram = "agent-dashboard";
    platforms = lib.platforms.linux;
  };
}
