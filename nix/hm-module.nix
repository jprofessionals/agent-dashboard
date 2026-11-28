self:
{ config, lib, pkgs, ... }:

let
  cfg = config.services.agent-dashboard;
  toml = pkgs.formats.toml { };
  settings = lib.recursiveUpdate {
    ui = { stale_minutes = 15; noack_minutes = 15; };
  } cfg.settings;
  # Listener options are authoritative over free-form settings.
  configFile = toml.generate "agent-dashboard-config.toml" (lib.recursiveUpdate settings {
    server = { host = "127.0.0.1"; port = cfg.port; };
  });
in
{
  options.services.agent-dashboard = {
    enable = lib.mkEnableOption "agent-dashboard, the local dashboard service for agent sessions";

    port = lib.mkOption {
      type = lib.types.port;
      default = 8765;
      description = "Loopback port the service listens on.";
    };

    settings = lib.mkOption {
      type = toml.type;
      default = { };
      description = "Additional TOML configuration, including project owners and access rules. Host and port are controlled by this module.";
    };

    package = lib.mkOption {
      type = lib.types.package;
      default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
      defaultText = lib.literalExpression "agent-dashboard.packages.\${system}.default";
      description = "The agent-dashboard package.";
    };
  };

  config = lib.mkIf cfg.enable (lib.mkMerge [
    {
      home.packages = [ cfg.package ];
      xdg.configFile."agent-dashboard/config.toml".source = configFile;

      systemd.user.services.agent-dashboard = {
        Unit = {
          Description = "agent-dashboard: live dashboards for agent sessions";
          # Restart on switch when the port changes, not only when the unit does.
          X-Restart-Triggers = [ "${configFile}" ];
        };
        Service = {
          # Explicit port: the unit may not see a non-default XDG_CONFIG_HOME.
          ExecStart = "${lib.getExe cfg.package} serve --port ${toString cfg.port}";
          Restart = "on-failure";
          RestartSec = 2;
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
    (lib.mkIf config.programs.claude-code.enable {
      programs.claude-code.skills.dashboard = builtins.readFile ../agent_dashboard/skill/SKILL.md;
    })
    (lib.mkIf config.programs.codex.enable {
      programs.codex.skills.dashboard = builtins.readFile ../agent_dashboard/skill/SKILL.md;
    })
  ]);
}
