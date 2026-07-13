This agent is used to perform security scan using A2A protocol

Security Agent
🛡️ Security Agent (A2A Validator)
An A2A-compliant Security Validation Agent that performs SAST validation using OpenGrep on source code repositories.
The agent is designed to run in Kubernetes, expose an A2A JSON-RPC interface, and execute validations asynchronously.
✨ Key Features
✅ A2A Protocol compliant
✅ JSON-RPC 2.0 via a2a-sdk
✅ Event-driven execution (non-blocking)
✅ Asynchronous background validation
✅ OpenGrep SAST scanning
✅ Kubernetes + Ingress ready
✅ Marketplace status callbacks

🧠 Architecture Overview
Client / Platform
|
|  JSON-RPC (A2A)
v
Ingress (/secagent)
|
FastAPI + A2A SDK
|
ValidatorAgentExecutor
|
Immediate ACK (event)
|
Background Validation
|
Marketplace Status API

Important Design Principles
The agent does NOT return JSON directly
Responses are emitted via A2A events
JSON-RPC wrapping is handled only by the A2A SDK
Heavy work runs in the background