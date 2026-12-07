// Centralized copy for InfoTooltip call sites. Named constants (not an
// id-keyed lookup map) so a typo'd import fails at compile time.

export const HELP_PIPELINE_VAR_NO_DESCRIPTION =
  "Value required by this app's install pipeline. Check the app's catalog docs " +
  '(pipeline.yaml) for details on what this should be.'

export const HELP_HTTPROUTE_HOSTNAME =
  'The public DNS hostname this app will be reachable at once installed. ' +
  'Enter host only — no http:// or https:// prefix.'

export const HELP_MAIN_UI_ROUTE_PICKER =
  'This app exposes more than one HTTPRoute. The one you pick here becomes the ' +
  "sidebar/iframe entry point; the others are still created but aren't linked from the sidebar."

export const HELP_YAML_EDITOR_MODE_TOGGLE =
  'Gui Editor parses your YAML into a form — easy to edit, but it can\'t preserve ' +
  'comments or exact formatting. Code Editor keeps everything but requires valid YAML syntax.'

export const HELP_YAML_PARSE_ERROR =
  "This YAML can't be parsed, so the Gui Editor can't render a form for it. " +
  'Switch to Code Editor to see and fix the syntax error.'

export const HELP_GATEWAY_HOSTNAME_PATTERN =
  'A wildcard pattern (e.g. *.example.com) lets every future app default to ' +
  '<app>.example.com. A non-wildcard pattern (e.g. example.com) instead defaults ' +
  'every app to <app>.<namespace>.example.com. This changes the default HTTPRoute ' +
  'hostname suggested for every app installed after this is set.'
