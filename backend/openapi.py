OPENAPI_SPEC = {
    "openapi": "3.1.0",
    "info": {
        "title": "RoadResQ API",
        "version": "1.0.0",
        "description": "Authenticated incident coordination API. External emergency services are not contacted.",
    },
    "servers": [{"url": "/"}],
    "components": {
        "securitySchemes": {
            "sessionCookie": {"type": "apiKey", "in": "cookie", "name": "session"},
            "csrfToken": {"type": "apiKey", "in": "header", "name": "X-CSRF-Token"},
        },
        "schemas": {
            "Error": {
                "type": "object",
                "required": ["error"],
                "properties": {"error": {"type": "string"}},
            },
            "Coordinates": {
                "type": "object",
                "required": ["latitude", "longitude"],
                "properties": {
                    "latitude": {"type": "number", "minimum": -90, "maximum": 90},
                    "longitude": {"type": "number", "minimum": -180, "maximum": 180},
                    "gps_accuracy": {"type": ["number", "null"], "minimum": 0},
                    "location_source": {"type": ["string", "null"]},
                },
            },
        },
    },
    "security": [{"sessionCookie": []}],
    "paths": {
        "/api/v1/health": {
            "get": {"security": [], "summary": "Check application liveness", "responses": {"200": {"description": "Service is running"}}}
        },
        "/api/v1/auth/csrf": {
            "get": {"security": [], "summary": "Get a CSRF token for sign-in", "responses": {"200": {"description": "CSRF token"}}}
        },
        "/api/v1/auth/login": {
            "post": {"security": [], "summary": "Create an authenticated session", "responses": {"200": {"description": "Signed in"}, "401": {"description": "Invalid credentials"}, "429": {"description": "Login rate limit exceeded"}}}
        },
        "/api/v1/auth/session": {
            "get": {"security": [], "summary": "Get the current user and roles, or null when signed out", "responses": {"200": {"description": "Current session state"}}}
        },
        "/api/v1/auth/logout": {
            "post": {"security": [{"sessionCookie": [], "csrfToken": []}], "summary": "Revoke the current session", "responses": {"200": {"description": "Signed out"}}}
        },
        "/api/v1/dashboard": {
            "get": {"summary": "Read dashboard data for authorized operations roles", "responses": {"200": {"description": "Dashboard records"}}}
        },
        "/api/v1/incidents": {
            "get": {"summary": "List incidents with pagination", "responses": {"200": {"description": "Paginated incident records"}}},
            "post": {"security": [{"sessionCookie": [], "csrfToken": []}], "summary": "Create an incident", "responses": {"201": {"description": "Incident created"}, "400": {"description": "Invalid input"}}},
        },
        "/api/v1/incidents/{id}": {
            "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "get": {"summary": "Read an incident", "responses": {"200": {"description": "Incident"}}},
            "patch": {"security": [{"sessionCookie": [], "csrfToken": []}], "summary": "Update incident details", "responses": {"200": {"description": "Incident updated"}}},
        },
        "/api/v1/incidents/{id}/passport": {
            "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "get": {"summary": "Read a Rescue Passport", "responses": {"200": {"description": "Passport"}}},
        },
        "/api/v1/incidents/{id}/location": {
            "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "patch": {"security": [{"sessionCookie": [], "csrfToken": []}], "summary": "Save a validated location update", "requestBody": {"required": True, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Coordinates"}}}}, "responses": {"200": {"description": "Location saved"}}},
        },
        "/api/v1/incidents/{id}/timeline": {
            "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "get": {"summary": "Read the incident timeline", "responses": {"200": {"description": "Timeline events"}}},
        },
        "/api/v1/facilities/nearby": {
            "get": {"summary": "Discover OpenStreetMap facilities near coordinates", "parameters": [{"name": "latitude", "in": "query", "required": True, "schema": {"type": "number"}}, {"name": "longitude", "in": "query", "required": True, "schema": {"type": "number"}}, {"name": "radius_km", "in": "query", "schema": {"type": "number", "default": 10}}], "responses": {"200": {"description": "Discovered facilities; clinical capabilities may be unknown"}, "503": {"description": "External data source unavailable"}}}
        },
        "/api/v1/ambulances/nearby": {
            "get": {"summary": "Find authenticated partner resources near coordinates", "responses": {"200": {"description": "Current partner resources"}}}
        },
        "/api/v1/analytics/overview": {
            "get": {"summary": "Read authorized analytics overview", "responses": {"200": {"description": "Database-derived metrics"}}}
        },
    },
}
