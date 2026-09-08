[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Bucket,

    [string]$Prefix = "releases/cassian",

    [string]$Region = "us-east-1"
)

$ErrorActionPreference = "Stop"

$repositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$commitSha = (git -C $repositoryRoot rev-parse HEAD).Trim()

if (-not $commitSha) {
    throw "Could not determine the current Git commit."
}

$artifactName = "$commitSha.zip"
$artifactPath = Join-Path $env:TEMP "cassian-$artifactName"
$s3Uri = "s3://$Bucket/$Prefix/$artifactName"

try {
    git -C $repositoryRoot archive --format=zip --output=$artifactPath HEAD

    aws s3 cp $artifactPath $s3Uri --region $Region --only-show-errors

    Write-Host ""
    Write-Host "Published immutable worker artifact:"
    Write-Host $s3Uri
    Write-Host ""
    Write-Host "Set this in .env:"
    Write-Host "EC2_WORKER_ARTIFACT_S3_URI=$s3Uri"
}
finally {
    if (Test-Path $artifactPath) {
        Remove-Item -LiteralPath $artifactPath -Force
    }
}