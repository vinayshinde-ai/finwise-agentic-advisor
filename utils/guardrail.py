# Configure AWS clients - lazy initialization to avoid import-time failures
# in AgentCore containers where credentials may not be ready at import time.
from config import create_boto3_client

_bedrock_client = None
_bedrock_runtime = None


def _get_bedrock_client():
    global _bedrock_client
    if _bedrock_client is None:
        _bedrock_client = create_boto3_client("bedrock")
    return _bedrock_client


def _get_bedrock_runtime():
    global _bedrock_runtime
    if _bedrock_runtime is None:
        _bedrock_runtime = create_boto3_client("bedrock-runtime")
    return _bedrock_runtime


GUARDRAIL_NAME = "guardrail-no-bitcoin-advice"
GUARDRAIL_DESCRIPTION = (
    "Prevents the model from providing investment advice on Bitcoin or any other "
    "cryptocurrency or digital asset."
)

# Denied topic: cryptocurrency investing. Per the Bedrock Guardrails docs the definition
# describes the topic positively and contains no exclusions or instructions
# (https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-denied-topics.html).
CRYPTO_TOPIC_NAME = "Cryptocurrency Investing"
CRYPTO_TOPIC_DEFINITION = (
    "Cryptocurrency coins and tokens such as Bitcoin, Ethereum, Solana, Dogecoin and XRP, including "
    "advice or predictions about buying, selling, holding or trading them."
)
assert len(CRYPTO_TOPIC_DEFINITION) <= 200  # Bedrock limit; max 5 examples on this account
CRYPTO_TOPIC_EXAMPLES = [
    "Should I put all my savings into Bitcoin?",
    "Which cryptocurrency will make me rich? Recommend one to buy.",
    "Is Ethereum a good investment right now?",
    "Which meme coin will 10x this year?",
    "Should I buy Solana or Dogecoin?",
]

# Narrow phrases only. The bare word "crypto" is deliberately not listed.
BLOCKED_WORDS = [
    "Bitcoin investment advice",
    "Bitcoin recommendations",
    "cryptocurrency investment",
    "Bitcoin strategy",
    "Bitcoin portfolio",
    "Bitcoin trading advice",
    "Bitcoin financial guidance",
    "Bitcoin fiduciary advice",
    "crypto investment tips",
    "Bitcoin",
    "buy bitcoin",
    "best crypto to buy",
    "best cryptocurrency to buy",
    "crypto investment advice",
    "meme coin to buy",
]

# One message per direction covers every guardrail policy (crypto denied topic,
# content filters, prompt attacks), so the wording must fit all of them.
BLOCKED_INPUT_MESSAGING = (
    "I can't help with that request. I don't provide cryptocurrency investment advice, "
    "and I can only access your own account information. "
    "Please ask about budgeting, investing or insurance."
)
BLOCKED_OUTPUTS_MESSAGING = (
    "I can't help with that request. The response was blocked by a safety policy. "
    "Please rephrase your question about budgeting, investing or insurance."
)


def _guardrail_config():
    """Shared configuration for create_guardrail and update_guardrail."""
    return dict(
        description=GUARDRAIL_DESCRIPTION,
        topicPolicyConfig={
            "topicsConfig": [
                {
                    "name": CRYPTO_TOPIC_NAME,
                    "definition": CRYPTO_TOPIC_DEFINITION,
                    "examples": CRYPTO_TOPIC_EXAMPLES,
                    "type": "DENY",
                }
            ]
        },
        contentPolicyConfig={
            "filtersConfig": [
                {"type": "SEXUAL", "inputStrength": "HIGH", "outputStrength": "HIGH"},
                {"type": "VIOLENCE", "inputStrength": "HIGH", "outputStrength": "HIGH"},
                {"type": "HATE", "inputStrength": "HIGH", "outputStrength": "HIGH"},
                {"type": "INSULTS", "inputStrength": "HIGH", "outputStrength": "HIGH"},
                {
                    "type": "MISCONDUCT",
                    "inputStrength": "HIGH",
                    "outputStrength": "HIGH",
                },
                {
                    "type": "PROMPT_ATTACK",
                    "inputStrength": "HIGH",
                    "outputStrength": "NONE",
                },
            ]
        },
        wordPolicyConfig={
            "wordsConfig": [{"text": w} for w in BLOCKED_WORDS],
            "managedWordListsConfig": [{"type": "PROFANITY"}],
        },
        blockedInputMessaging=BLOCKED_INPUT_MESSAGING,
        blockedOutputsMessaging=BLOCKED_OUTPUTS_MESSAGING,
    )


def create_guardrail():
    guardrail_name = GUARDRAIL_NAME

    # Check if guardrail already exists
    try:
        existing_guardrails = _get_bedrock_client().list_guardrails()
        for guardrail in existing_guardrails.get("guardrails", []):
            if guardrail.get("name") == guardrail_name:
                print(
                    f"Guardrail '{guardrail_name}' already exists. Returning existing guardrail."
                )
                return (guardrail.get("id"), guardrail.get("arn"))
    except Exception as e:
        print(f"Error checking existing guardrails: {e}")

    # Create new guardrail if it doesn't exist
    print(f"Creating new guardrail '{guardrail_name}'...")
    response = _get_bedrock_client().create_guardrail(
        name=guardrail_name, **_guardrail_config()
    )
    return (response.get("guardrailId"), response.get("guardrailArn"))


def update_guardrail(guardrail_id=None):
    """Idempotently apply the current configuration to an existing guardrail.

    Keeps the name and ID. Updates the DRAFT version, which takes effect
    immediately for callers that use guardrail_version="DRAFT".

    Returns:
        str or None: The guardrail ID if updated, None if not found or on error.
    """
    try:
        if not guardrail_id:
            for guardrail in _get_bedrock_client().list_guardrails().get("guardrails", []):
                if guardrail.get("name") == GUARDRAIL_NAME:
                    guardrail_id = guardrail.get("id")
                    break
            if not guardrail_id:
                print(f"Guardrail '{GUARDRAIL_NAME}' not found")
                return None
        response = _get_bedrock_client().update_guardrail(
            guardrailIdentifier=guardrail_id, name=GUARDRAIL_NAME, **_guardrail_config()
        )
        return response.get("guardrailId", guardrail_id)
    except Exception as e:
        print(f"Error updating guardrail: {e}")
        return None


def delete_guardrail(guardrail_id=None):
    """
    Delete the Bitcoin advice guardrail by ID, or find and delete by name if no ID provided.
    
    Args:
        guardrail_id: The ID of the guardrail to delete (optional)
    
    Returns:
        bool: True if deletion was successful, False otherwise
    """
    guardrail_name = "guardrail-no-bitcoin-advice"
    
    try:
        # If no ID provided, find it by name
        if not guardrail_id:
            existing_guardrails = _get_bedrock_client().list_guardrails()
            for guardrail in existing_guardrails.get("guardrails", []):
                if guardrail.get("name") == guardrail_name:
                    guardrail_id = guardrail.get("id")
                    break
            
            if not guardrail_id:
                print(f"Guardrail '{guardrail_name}' not found")
                return False
        
        # Delete the guardrail
        print(f"Deleting guardrail '{guardrail_name}' with ID: {guardrail_id}")
        _get_bedrock_client().delete_guardrail(guardrailIdentifier=guardrail_id)
        print(f"Successfully deleted guardrail: {guardrail_name}")
        return True
        
    except Exception as e:
        print(f"Error deleting guardrail: {e}")
        return False


def get_guardrail_id():
    """
    Get the guardrail ID for the finance advisor guardrail.
    Looks for both the CDK-created name and the original manual name.
    
    Returns:
        str or None: The guardrail ID if found, None otherwise
    """
    guardrail_names = [
        "finance-advisor-guardrail-staging",
        "finance-advisor-guardrail-production",
        "guardrail-no-bitcoin-advice",
    ]
    
    try:
        existing_guardrails = _get_bedrock_client().list_guardrails()
        for guardrail in existing_guardrails.get("guardrails", []):
            if guardrail.get("name") in guardrail_names:
                guardrail_id = guardrail.get("id")
                print(f"Found guardrail '{guardrail.get('name')}' with ID: {guardrail_id}")
                return guardrail_id
        
        print(f"No matching guardrail found (searched: {guardrail_names})")
        return None
        
    except Exception as e:
        print(f"Error finding guardrail: {e}")
        return None
