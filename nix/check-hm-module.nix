{ self, pkgs }:
let
  inherit (pkgs) lib;
  evaluated = lib.evalModules {
    specialArgs = { inherit pkgs; };
    modules = [
      (import ./hm-module.nix self)
      ({ lib, ... }: {
        options = {
          home.packages = lib.mkOption { type = lib.types.listOf lib.types.package; default = [ ]; };
          xdg.configFile = lib.mkOption { type = lib.types.attrsOf lib.types.anything; default = { }; };
          systemd.user.services = lib.mkOption { type = lib.types.attrsOf lib.types.anything; default = { }; };
          programs.claude-code.enable = lib.mkOption { type = lib.types.bool; default = false; };
          programs.claude-code.skills = lib.mkOption { type = lib.types.attrsOf lib.types.str; default = { }; };
          programs.codex.enable = lib.mkOption { type = lib.types.bool; default = false; };
          programs.codex.skills = lib.mkOption { type = lib.types.attrsOf lib.types.str; default = { }; };
        };
      })
      {
        services.agent-dashboard = {
          enable = true;
          port = 18767;
          # Synthetic executable avoids building the application for module evaluation.
          package = pkgs.writeShellApplication { name = "agent-dashboard"; text = "exit 0"; };
          settings = {
            server = { host = "0.0.0.0"; port = 1; };
            ui.stale_minutes = 23;
            projects.synthetic = { title = "Synthetic Project"; owning_user = "owner"; };
            access = {
              multiuser = true;
              users.owner.default = "write";
              users.reader = {
                default = "none";
                projects.synthetic = "read";
                dashboards."synthetic/future" = "write";
              };
            };
          };
        };
        programs.claude-code.enable = true;
        programs.codex.enable = true;
      }
    ];
  };
  cfg = evaluated.config;
  generated = cfg.xdg.configFile."agent-dashboard/config.toml".source;
  unit = cfg.systemd.user.services.agent-dashboard;
in
assert unit.Service.ExecStart == "${lib.getExe cfg.services.agent-dashboard.package} serve --port 18767";
assert unit.Unit.X-Restart-Triggers == [ "${generated}" ];
assert cfg.programs.claude-code.skills.dashboard == builtins.readFile ../agent_dashboard/skill/SKILL.md;
assert cfg.programs.codex.skills.dashboard == builtins.readFile ../agent_dashboard/skill/SKILL.md;
pkgs.runCommand "agent-dashboard-hm-module-check" { nativeBuildInputs = [ pkgs.python3 ]; } ''
  python3 - ${generated} <<'PY'
import sys, tomllib
with open(sys.argv[1], "rb") as f:
    cfg = tomllib.load(f)
assert cfg["server"] == {"host": "127.0.0.1", "port": 18767}, cfg
assert cfg["ui"] == {"stale_minutes": 23, "noack_minutes": 15}, cfg
assert cfg["projects"]["synthetic"] == {"title": "Synthetic Project", "owning_user": "owner"}
assert cfg["access"]["multiuser"] is True
assert cfg["access"]["users"]["owner"]["default"] == "write"
assert cfg["access"]["users"]["reader"]["projects"]["synthetic"] == "read"
assert cfg["access"]["users"]["reader"]["dashboards"]["synthetic/future"] == "write"
PY
  cp ${generated} "$out"
''
