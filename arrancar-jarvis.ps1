# Abre Jarvis al iniciar sesión: Claude Code minimizado, en esta carpeta, retomando su conversación.
# El mod (mod-claude-code, cargado por CLAUDE_CODE_PLUGIN_DIRS) abre la ventana de la esfera al empezar.
$jarvis = $PSScriptRoot

# claude.exe: el instalado en el PATH o, si no, el que trae la extensión de VS Code (la versión más nueva).
$claude = (Get-Command claude -ErrorAction SilentlyContinue).Source
if (-not $claude) {
    $claude = Get-ChildItem "$env:USERPROFILE\.vscode\extensions\anthropic.claude-code-*\resources\native-binary\claude.exe" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $claude) {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show('No encuentro Claude Code (ni en el PATH ni en la extensión de VS Code).', 'Jarvis') | Out-Null
    exit 1
}

# Retomar la conversación de Jarvis si ya hay una en esta carpeta; si no, empezar una nueva.
$history = Get-ChildItem "$env:USERPROFILE\.claude\projects" -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like '*Desktop-jarvis' } |
    ForEach-Object { Get-ChildItem $_.FullName -Filter *.jsonl -ErrorAction SilentlyContinue } | Select-Object -First 1
$arguments = if ($history) { @('--continue') } else { @() }

# Claude Code es el cerebro: arranca minimizado en la barra de tareas y lo que se ve es la esfera (13-11-2026, Jorge:
# «no quiero que me abra el Claude, quiero que me abras tu interfaz»). En conhost y no en Windows Terminal, que no
# se deja abrir minimizado. La carpeta tiene que estar aceptada como de confianza (una vez): si no, se queda en esa
# pregunta y el mod no carga.
Start-Process conhost.exe -ArgumentList (@("`"$claude`"") + $arguments) -WorkingDirectory $jarvis -WindowStyle Minimized
