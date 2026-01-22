"""
Tests for Rate Limiting Feature (F052)

These tests verify rate limiting functionality:
- 100 requests per minute threshold
- Rate limit error after threshold
- Reset after window expires
"""

import time
import pytest
from src.agent import (
    RateLimiter,
    is_rate_limited,
    record_request,
    get_rate_limit_remaining,
    clear_rate_limiter,
    RATE_LIMIT_REQUESTS,
    RATE_LIMIT_WINDOW_SECONDS,
)


class TestRateLimiter:
    """Test the rate limiter class"""

    def test_rate_limiter_allows_initial_requests(self):
        """Rate limiter should allow first request"""
        clear_rate_limiter()

        # First request should be allowed
        assert is_rate_limited("user-1") is False

    def test_rate_limiter_tracks_requests(self):
        """Rate limiter should track requests"""
        clear_rate_limiter()

        # Record some requests
        for _ in range(5):
            record_request("user-2")

        # Should still have capacity
        remaining = get_rate_limit_remaining("user-2")
        assert remaining == RATE_LIMIT_REQUESTS - 5

    def test_rate_limiter_enforces_limit(self):
        """T002: Verify rate limit message after threshold"""
        clear_rate_limiter()

        # Record exactly the limit number of requests
        for _ in range(RATE_LIMIT_REQUESTS):
            record_request("user-3")

        # Next request should be rate limited
        assert is_rate_limited("user-3") is True

    def test_rate_limiter_per_user(self):
        """Each user has their own rate limit"""
        clear_rate_limiter()

        # Fill user-4's quota
        for _ in range(RATE_LIMIT_REQUESTS):
            record_request("user-4")

        # user-4 should be limited
        assert is_rate_limited("user-4") is True

        # user-5 should not be limited
        assert is_rate_limited("user-5") is False


class TestSlidingWindow:
    """Test the sliding window behavior"""

    def test_old_requests_expire(self):
        """T003: Wait 1 minute, verify can send again"""
        from src.agent import _rate_limiter

        clear_rate_limiter()

        # Record requests with old timestamps (61 seconds ago)
        old_time = time.time() - (RATE_LIMIT_WINDOW_SECONDS + 1)
        _rate_limiter["user-6"] = [old_time] * RATE_LIMIT_REQUESTS

        # Old requests should have expired, so not rate limited
        assert is_rate_limited("user-6") is False

    def test_mixed_old_and_new_requests(self):
        """Mix of old and new requests should count only new ones"""
        from src.agent import _rate_limiter

        clear_rate_limiter()

        # Add 50 old requests (should be ignored)
        old_time = time.time() - (RATE_LIMIT_WINDOW_SECONDS + 1)
        _rate_limiter["user-7"] = [old_time] * 50

        # Add 50 new requests
        for _ in range(50):
            record_request("user-7")

        # Should have 50 remaining (only new requests count)
        remaining = get_rate_limit_remaining("user-7")
        assert remaining == RATE_LIMIT_REQUESTS - 50


class TestRateLimitIntegration:
    """Integration tests for rate limiting"""

    def test_rapid_fire_requests(self):
        """T001: Send 100 messages in 1 minute"""
        clear_rate_limiter()

        # Send exactly the limit
        for i in range(RATE_LIMIT_REQUESTS):
            assert is_rate_limited("user-8") is False
            record_request("user-8")

        # 101st request should be limited
        assert is_rate_limited("user-8") is True

    def test_rate_limit_remaining_decreases(self):
        """Remaining quota should decrease with each request"""
        clear_rate_limiter()

        initial = get_rate_limit_remaining("user-9")
        assert initial == RATE_LIMIT_REQUESTS

        record_request("user-9")
        after_one = get_rate_limit_remaining("user-9")
        assert after_one == RATE_LIMIT_REQUESTS - 1

    def test_get_remaining_for_unknown_user(self):
        """Unknown user should have full quota"""
        clear_rate_limiter()

        remaining = get_rate_limit_remaining("unknown-user")
        assert remaining == RATE_LIMIT_REQUESTS


class TestRateLimitConfiguration:
    """Test rate limit configuration"""

    def test_rate_limit_requests_is_100(self):
        """Rate limit should be 100 requests"""
        assert RATE_LIMIT_REQUESTS == 100

    def test_rate_limit_window_is_60_seconds(self):
        """Rate limit window should be 60 seconds"""
        assert RATE_LIMIT_WINDOW_SECONDS == 60
