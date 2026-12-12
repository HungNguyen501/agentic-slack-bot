class AccessControlRequestError(Exception):
    """A data access or secret request that can't go on; the message is the text for the requester (a refusal or a failure)."""
