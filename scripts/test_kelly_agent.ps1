param(
    [string]$BaseUrl = "http://localhost:8012",
    [string]$ModelBaseUrl = "http://3.93.42.33:3000/api/v1",
    [string]$ModelName = "gpt-5.4",
    [string]$ModelApiKey = "",
    [string]$BusinessToken = "",
    [string]$Prompt = "Recommend 3 copy-trading wallets and explain why.",
    [switch]$BackendOnly,
    [switch]$ModelOnly
)

$ErrorActionPreference = "Stop"

function Write-Step {
    param([string]$Message)
    Write-Host "`n=== $Message ===" -ForegroundColor Cyan
}

function Get-ErrorResponseBody {
    param($Exception)

    $response = $Exception.Response
    if ($null -eq $response) {
        return ""
    }

    try {
        if ($response.PSObject.Properties.Name -contains "Content" -and $null -ne $response.Content) {
            return $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
        }

        if ($response -is [System.Net.HttpWebResponse]) {
            $stream = $response.GetResponseStream()
            if ($null -eq $stream) {
                return ""
            }

            $reader = New-Object System.IO.StreamReader($stream)
            try {
                return $reader.ReadToEnd()
            }
            finally {
                $reader.Dispose()
                $stream.Dispose()
            }
        }
    }
    catch {
        return ""
    }

    return ""
}

function Invoke-JsonRequest {
    param(
        [string]$Uri,
        [string]$Method,
        [hashtable]$Headers = @{},
        $Body = $null
    )

    try {
        if ($null -eq $Body) {
            return Invoke-RestMethod -Uri $Uri -Method $Method -Headers $Headers
        }

        $jsonBody = $Body | ConvertTo-Json -Depth 10
        return Invoke-RestMethod -Uri $Uri -Method $Method -Headers $Headers -Body $jsonBody
    }
    catch {
        $responseBody = Get-ErrorResponseBody -Exception $_.Exception
        if ($responseBody) {
            throw "HTTP $Method $Uri failed: $($_.Exception.Message)`nResponse body:`n$responseBody"
        }

        throw "HTTP $Method $Uri failed: $($_.Exception.Message)"
    }
}

function Invoke-TextRequest {
    param(
        [string]$Uri,
        [string]$Method,
        [hashtable]$Headers = @{},
        $Body = $null
    )

    try {
        if ($null -eq $Body) {
            return Invoke-WebRequest -Uri $Uri -Method $Method -Headers $Headers
        }

        $jsonBody = $Body | ConvertTo-Json -Depth 10
        return Invoke-WebRequest -Uri $Uri -Method $Method -Headers $Headers -Body $jsonBody
    }
    catch {
        $responseBody = Get-ErrorResponseBody -Exception $_.Exception
        if ($responseBody) {
            throw "HTTP $Method $Uri failed: $($_.Exception.Message)`nResponse body:`n$responseBody"
        }

        throw "HTTP $Method $Uri failed: $($_.Exception.Message)"
    }
}

function Get-ChatCompletionText {
    param($Response)

    if ($null -eq $Response) {
        return ""
    }

    if ($Response -is [string]) {
        $parts = New-Object System.Collections.Generic.List[string]
        $lines = $Response -split "`r?`n"
        foreach ($line in $lines) {
            $trimmed = $line.Trim()
            if (-not $trimmed.StartsWith("data:")) {
                continue
            }

            $payload = $trimmed.Substring(5).Trim()
            if (-not $payload -or $payload -eq "[DONE]") {
                continue
            }

            try {
                $chunk = $payload | ConvertFrom-Json -Depth 20
            }
            catch {
                continue
            }

            foreach ($choice in @($chunk.choices | Where-Object { $null -ne $_ })) {
                if ($null -ne $choice.delta -and $null -ne $choice.delta.content) {
                    $parts.Add([string]$choice.delta.content)
                }
                elseif ($null -ne $choice.message -and $null -ne $choice.message.content) {
                    $parts.Add([string]$choice.message.content)
                }
            }
        }

        if ($parts.Count -gt 0) {
            return ($parts -join "")
        }

        return $Response.Trim()
    }

    $choices = @($Response.choices | Where-Object { $null -ne $_ })
    foreach ($choice in $choices) {
        if ($null -ne $choice.message -and $null -ne $choice.message.content) {
            return [string]$choice.message.content
        }

        if ($null -ne $choice.delta -and $null -ne $choice.delta.content) {
            return [string]$choice.delta.content
        }
    }

    return ""
}

try {
    if (-not $ModelOnly) {
        Write-Step "Testing unauthenticated Kelly endpoints"

        $prompts = Invoke-JsonRequest -Uri "$BaseUrl/api/v1/kelly/agent/prompts" -Method "Get"
        Write-Host "Prompts endpoint OK. Count: $($prompts.Count)"

        $runtime = Invoke-JsonRequest -Uri "$BaseUrl/api/v1/kelly/runtime" -Method "Get"
        $eventCount = @($runtime.events).Count
        $heartbeatCount = @($runtime.heartbeats).Count
        Write-Host "Runtime endpoint OK. events=$eventCount heartbeats=$heartbeatCount"
    }

    if (-not $BackendOnly) {
        if ($ModelApiKey) {
            Write-Step "Testing model connectivity"

            $modelHeaders = @{
                Authorization = "Bearer $ModelApiKey"
                "Content-Type" = "application/json"
            }

            $modelBody = @{
                model = $ModelName
                messages = @(
                    @{
                        role = "user"
                        content = "Reply with: model connectivity test passed"
                    }
                )
                max_tokens = 100
                stream = $true
            }

            $modelResponse = Invoke-TextRequest -Uri "$ModelBaseUrl/chat/completions" -Method "Post" -Headers $modelHeaders -Body $modelBody
            $modelReply = Get-ChatCompletionText -Response $modelResponse.Content
            if (-not $modelReply) {
                $modelReply = "[streamed response received without text payload]"
            }
            Write-Host "Model endpoint OK. Reply: $modelReply"
        }
        else {
            Write-Host "Skipping model connectivity test. Pass -ModelApiKey to enable it." -ForegroundColor Yellow
        }
    }

    if (-not $ModelOnly) {
        if ($BusinessToken) {
            Write-Step "Testing authenticated Kelly agent flow"

            $agentHeaders = @{
                Authorization = "Bearer $BusinessToken"
                "Content-Type" = "application/json"
            }

            $sessionBody = @{
                title = "PowerShell Kelly Agent Test"
            }
            $session = Invoke-JsonRequest -Uri "$BaseUrl/api/v1/kelly/agent/sessions" -Method "Post" -Headers $agentHeaders -Body $sessionBody
            Write-Host "Session created: $($session.session_id)"

            $messageBody = @{
                content = $Prompt
            }
            $messageResult = Invoke-JsonRequest -Uri "$BaseUrl/api/v1/kelly/agent/sessions/$($session.session_id)/messages" -Method "Post" -Headers $agentHeaders -Body $messageBody
            $assistantMessage = @($messageResult.messages | Where-Object { $_.role -eq "assistant" })[0]
            Write-Host "Assistant reply:`n$($assistantMessage.content)"

            $detail = Invoke-JsonRequest -Uri "$BaseUrl/api/v1/kelly/agent/sessions/$($session.session_id)" -Method "Get" -Headers $agentHeaders
            Write-Host "Session detail OK. message_count=$($detail.message_count)"
        }
        else {
            Write-Host "Skipping authenticated agent flow. Pass -BusinessToken to enable it." -ForegroundColor Yellow
        }
    }

    Write-Host "`nAll requested checks completed." -ForegroundColor Green
}
catch {
    Write-Host "`nTest failed: $($_.Exception.Message)" -ForegroundColor Red
    throw
}
