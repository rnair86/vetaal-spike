package server

import "strings"

// ParseAuthHeader returns the token from an HTTP Authorization header.
func ParseAuthHeader(h string) string {
	return strings.TrimPrefix(h, "Bearer ")
}
