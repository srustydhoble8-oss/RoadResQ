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
            "LocationUpdate": {
                "type": "object",
                "properties": {
                    "latitude": {"type": ["number", "null"], "minimum": -90, "maximum": 90},
                    "longitude": {"type": ["number", "null"], "minimum": -180, "maximum": 180},
                    "gps_accuracy": {"type": ["number", "null"], "minimum": 0},
                    "location_source": {
                        "type": "string",
                        "enum": ["browser_gps", "manual_map", "manual_coordinates", "simulated", "not_captured", "cleared", "unknown"],
                    },
                    "road_name": {"type": "string", "maxLength": 160},
                    "travel_direction": {"type": "string", "maxLength": 80},
                    "carriageway": {"type": "string", "maxLength": 80},
                    "kilometre_marker": {"type": "string", "maxLength": 80},
                    "landmark": {"type": "string", "maxLength": 500},
                    "access_point": {"type": "string", "maxLength": 500},
                    "additional_location_notes": {"type": "string", "maxLength": 2000},
                    "people_count": {"type": ["integer", "null"], "minimum": 0},
                },
                "additionalProperties": False,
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
        "/api/v1/admin/account-roles": {
            "get": {"security": [{"sessionCookie": []}], "summary": "List roles an administrator may assign", "responses": {"200": {"description": "Available roles"}, "401": {"description": "Authentication required"}, "403": {"description": "Administrator role required"}}}
        },
        "/api/v1/admin/accounts": {
            "post": {"security": [{"sessionCookie": [], "csrfToken": []}], "summary": "Create an account as an administrator", "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["display_name", "email", "password", "role"], "properties": {"display_name": {"type": "string", "maxLength": 160}, "email": {"type": "string", "format": "email", "maxLength": 320}, "password": {"type": "string", "minLength": 12, "maxLength": 128}, "role": {"type": "string"}}}}}}, "responses": {"201": {"description": "Account created"}, "400": {"description": "Invalid account details"}, "401": {"description": "Authentication required"}, "403": {"description": "Administrator role required"}, "409": {"description": "Email already exists"}}}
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
            "get": {"summary": "Read an authorized Rescue Passport with location and verification history", "responses": {"200": {"description": "Passport"}, "401": {"description": "Authentication required"}, "403": {"description": "Operations role required"}, "404": {"description": "Incident not found"}}},
        },
        "/api/v1/incidents/{id}/location": {
            "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "patch": {"security": [{"sessionCookie": [], "csrfToken": []}], "summary": "Save a validated location correction and append location history", "requestBody": {"required": True, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/LocationUpdate"}}}}, "responses": {"200": {"description": "Location saved"}, "400": {"description": "Invalid location data"}, "401": {"description": "Authentication required"}, "403": {"description": "Insufficient role or CSRF token"}, "404": {"description": "Incident not found"}}},
        },
        "/api/v1/incidents/{id}/verify-location": {
            "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "post": {
                "security": [{"sessionCookie": [], "csrfToken": []}],
                "summary": "Record an authorized location verification decision",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "verification_status": {"type": "string", "enum": ["Pending Verification", "Verified", "Rejected", "Requires Correction"]},
                                    "verified": {"type": "boolean", "deprecated": True},
                                    "notes": {"type": "string", "maxLength": 1000},
                                },
                                "additionalProperties": False,
                            }
                        }
                    },
                },
                "responses": {
                    "200": {"description": "Verification decision recorded"},
                    "400": {"description": "Invalid decision or missing coordinates/notes"},
                    "401": {"description": "Authentication required"},
                    "403": {"description": "Insufficient role or CSRF token"},
                    "404": {"description": "Incident not found"},
                    "409": {"description": "Invalid verification transition"},
                },
            },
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
        "/api/v1/ambulances/{ambulance_id}/status": {
            "parameters": [{"name": "ambulance_id", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "patch": {"security": [{"sessionCookie": [], "csrfToken": []}], "summary": "Update an ambulance status", "responses": {"200": {"description": "Status updated"}, "400": {"description": "Invalid status"}, "401": {"description": "Authentication required"}, "403": {"description": "Insufficient role"}, "404": {"description": "Ambulance not found"}}},
        },
        "/api/v1/incidents/{id}/hospital-selection": {
            "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
            "post": {"security": [{"sessionCookie": [], "csrfToken": []}], "summary": "Record a local hospital candidate selection", "responses": {"200": {"description": "Selection recorded"}, "404": {"description": "Incident or hospital not found"}}},
        },
        "/api/v1/analytics/overview": {
            "get": {"summary": "Read authorized analytics overview", "responses": {"200": {"description": "Database-derived metrics"}}}
        },
    },
}
