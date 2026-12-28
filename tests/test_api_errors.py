import unittest

from ObyG.infra.api_errors import ApiErrorKind, classify_api_error


class _CodedError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class TestClassifyApiError(unittest.TestCase):
    def test_429_with_overloaded_text_is_rate_limit_not_503(self) -> None:
        result = classify_api_error(Exception("429 RESOURCE_EXHAUSTED. model is overloaded, high demand"))
        self.assertEqual(result.kind, ApiErrorKind.RATE_LIMIT_RPM)
        self.assertEqual(result.status, 429)
        self.assertNotIn("503", result.message_vi)

    def test_status_attribute_wins_over_text(self) -> None:
        result = classify_api_error(_CodedError(429, "service UNAVAILABLE overloaded"))
        self.assertEqual(result.kind, ApiErrorKind.RATE_LIMIT_RPM)

    def test_daily_quota(self) -> None:
        msg = "429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel-FreeTier exceeded"
        result = classify_api_error(Exception(msg))
        self.assertEqual(result.kind, ApiErrorKind.QUOTA_DAILY)
        self.assertTrue(result.is_fatal)

    def test_token_per_minute_quota(self) -> None:
        msg = "429 RESOURCE_EXHAUSTED GenerateContentInputTokensPerModelPerMinute-FreeTier"
        self.assertEqual(classify_api_error(Exception(msg)).kind, ApiErrorKind.QUOTA_TPM)

    def test_real_503(self) -> None:
        result = classify_api_error(Exception("503 UNAVAILABLE. The model is overloaded."))
        self.assertEqual(result.kind, ApiErrorKind.SERVER_OVERLOAD)
        self.assertFalse(result.is_fatal)

    def test_key_model_and_bad_request_are_fatal(self) -> None:
        for text, kind in (
            ("403 PERMISSION_DENIED", ApiErrorKind.KEY_INVALID),
            ("API_KEY_INVALID", ApiErrorKind.KEY_INVALID),
            ("404 NOT_FOUND model", ApiErrorKind.MODEL_NOT_FOUND),
            ("400 INVALID_ARGUMENT", ApiErrorKind.BAD_REQUEST),
        ):
            with self.subTest(text=text):
                result = classify_api_error(Exception(text))
                self.assertEqual(result.kind, kind)
                self.assertTrue(result.is_fatal)

    def test_network_and_unknown(self) -> None:
        self.assertEqual(classify_api_error(Exception("Connection timed out")).kind, ApiErrorKind.NETWORK)
        self.assertEqual(classify_api_error(Exception("weird")).kind, ApiErrorKind.UNKNOWN)

    def test_504_deadline_exceeded_is_retryable_network_error(self) -> None:
        result = classify_api_error(
            Exception(
                "504 DEADLINE_EXCEEDED. {'error': {'code': 504, "
                "'message': 'Deadline expired before operation could complete.', "
                "'status': 'DEADLINE_EXCEEDED'}}"
            )
        )
        self.assertEqual(result.kind, ApiErrorKind.NETWORK)
        self.assertEqual(result.status, 504)
        self.assertFalse(result.is_fatal)

    def test_retry_after_is_parsed_and_clamped(self) -> None:
        self.assertEqual(classify_api_error(Exception("429 ... 'retryDelay': '34s'")).retry_after_sec, 34.0)
        self.assertEqual(classify_api_error(Exception("429 Please retry in 1s")).retry_after_sec, 5.0)
        self.assertEqual(classify_api_error(Exception("429 retryDelay 9999s")).retry_after_sec, 300.0)
        self.assertIsNone(classify_api_error(Exception("429 nope")).retry_after_sec)

    def test_api_key_is_redacted(self) -> None:
        key = "AIzaSyDUMMYKEYDUMMYKEYDUMMYKEY12345"
        result = classify_api_error(Exception(f"400 INVALID_ARGUMENT key={key}"), api_key=key)
        self.assertNotIn(key, result.detail)
        self.assertNotIn(key, result.message_vi)
        other = classify_api_error(Exception(f"400 bad {key}"))
        self.assertNotIn(key, other.detail)

    def test_english_error_messages(self) -> None:
        result = classify_api_error(Exception("429 RESOURCE_EXHAUSTED"))
        self.assertIn("Vượt giới hạn", result.message("vi"))
        self.assertIn("Rate limit", result.message("en"))
        self.assertEqual(result.message("en"), result.message_en)

        from ObyG.ocr.batch_runner import format_progress_status

        self.assertIn("threads", format_progress_status(2, 10, 4, 12.0, ui_language="en"))
        self.assertIn("luồng", format_progress_status(2, 10, 4, 12.0, ui_language="vi"))


if __name__ == "__main__":
    unittest.main()
