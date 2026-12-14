# Windows Task Scheduler script for earn-radar
$ErrorActionPreference = "Stop"
Set-Location -Path (Split-Path -Parent $PSScriptRoot)
earn-radar scan
