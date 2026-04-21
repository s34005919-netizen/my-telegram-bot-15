param(
    [Parameter(Mandatory = $true)]
    [string]$ServerIp,

    [Parameter(Mandatory = $true)]
    [string]$ServerUser,

    [string]$ServerPath = "/opt/school-bot",
    [int]$RunHours = 24
)

$ErrorActionPreference = "Stop"

function Assert-LastExitCode {
    param(
        [string]$StepName
    )
    if ($LASTEXITCODE -ne 0) {
        throw "Step failed: $StepName (exit code: $LASTEXITCODE)"
    }
}

Write-Host "1) Creating deploy archive..."
$archiveName = "school-bot-deploy.tar.gz"
if (Test-Path $archiveName) { Remove-Item $archiveName -Force }
tar -czf $archiveName bot.py requirements.txt .env local_ai_vocabulary.json server_setup_24h.sh
Assert-LastExitCode "Create deploy archive"

Write-Host "2) Uploading archive and setup script..."
scp $archiveName "${ServerUser}@${ServerIp}:~/"
Assert-LastExitCode "Upload archive via scp"

Write-Host "3) Extracting and starting bot on server..."
$remoteCommand = @"
set -e
mkdir -p $ServerPath
cd $ServerPath
tar -xzf ~/school-bot-deploy.tar.gz
chmod +x server_setup_24h.sh
./server_setup_24h.sh $ServerPath $RunHours
"@
ssh "${ServerUser}@${ServerIp}" $remoteCommand
Assert-LastExitCode "Execute remote setup via ssh"

Write-Host "Done. Bot is running on server for $RunHours hours."
Write-Host "Check logs: ssh ${ServerUser}@${ServerIp} 'tail -n 50 $ServerPath/bot_24h.log'"
