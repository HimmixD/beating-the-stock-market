SEC_CONCEPT_MAP = {
    "revenue": [
        "Revenues",
        "SalesRevenueNet",
        "SalesRevenueGoodsNet",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "RevenuesNetOfInterestExpense",
        # Additional common variations
        "Revenue",
        "TotalRevenue",
        "SalesRevenueServicesNet",
        "SalesRevenueGoodsAndServicesNet",
        "RevenueBeforeTax",
    ],
    "net_income": [
        "NetIncomeLoss",
        "NetIncomeLossAvailableToCommonStockholdersBasic",
        "NetIncomeLossAttributableToParent",
        "NetIncomeLossAttributableToParentBasic",
        "ProfitLoss",
        # Additional common variations
        "NetIncome",
        "IncomeLoss",
    ],
    "operating_income": [
        "OperatingIncomeLoss",
        "OperatingIncome",
        "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
    ],
    "gross_profit": [
        "GrossProfit",
        "GrossProfitLoss",
    ],
    "assets": [
        "Assets",
        "TotalAssets",
    ],
    "total_assets": [
        "Assets",
        "TotalAssets",
    ],
    "eps_basic": [
        "EarningsPerShareBasic",
        "EarningsPerShareBasicAndDiluted",
    ],
    "eps_diluted": [
        "EarningsPerShareDiluted",
        "EarningsPerShareBasicAndDiluted",
    ],
    "shares_outstanding": [
        "EntityCommonStockSharesOutstanding",
        "CommonStockSharesOutstanding",
        "WeightedAverageNumberOfSharesOutstandingBasic",
        "WeightedAverageNumberOfDilutedSharesOutstanding",
    ],
    "liabilities": [
        "Liabilities",
        "TotalLiabilities",
    ],
    "equity": [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        "TotalEquity",
        "ShareholdersEquity",
    ],
    "operating_cash_flow": [
        "NetCashProvidedByUsedInOperatingActivities",
        "OperatingCashFlow",
    ],
    "cash": [
        "CashAndCashEquivalents",
        "CashCashEquivalent",
        # <-- HinzugefÃ¼gt fÃ¼r Statement-Typen
    ],
    "capex": [
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
        "CapitalExpenditure",
        "CapEx",
    ],
    "free_cash_flow": [
        "FreeCashFlow",
        "OperatingCashFlowLessCapitalExpenditure",
        "NetCashProvidedByUsedInOperatingActivitiesLessCapitalExpenditures",
    ],
    "research_development": [
        "PaymentsForResearchAndDevelopment",
        "ResearchDevelopmentCosts",
    ],
    "depreciation": [
        "Depreciation",
        "DepreciationAndAmortization",
    ],
    "interest_expense": [
        "InterestExpense",
        "InterestCost",
    ],
    "tax_expense": [
        "TaxExpense",
        "ProvisionForIncomeTax",
    ],
    "earnings_per_share": [
        "EarningsPerShareBasic",
        "EarningsPerShareDiluted",
    ],
    "dividends": [
        "CashDividendsPerShare",
        "DividendsPerShare",
    ],
}

def _fuzzy_concept_match(concept: str, possible_concepts: list) -> str | None:
    """
    Fuzzy match a concept name against possible concept names.
    Uses simple substring matching as a fallback when exact match fails.
    """
    concept_lower = concept.lower()

    # First try exact match (case-insensitive)
    for possible in possible_concepts:
        if possible.lower() == concept_lower:
            return possible

    # Try substring match: if concept is substring of possible or vice versa
    for possible in possible_concepts:
        if concept_lower in possible.lower() or possible.lower() in concept_lower:
            return possible

    # Try startswith match
    for possible in possible_concepts:
        if possible.lower().startswith(concept_lower) or concept_lower.startswith(possible.lower()):
            return possible

    return None


def get_possible_concepts(concept: str) -> list:
    """Get possible concept names from SEC_CONCEPT_MAP, with fuzzy fallback."""
    normalized = concept.strip().lower().replace(" ", "_").replace("-", "_")
    possible = SEC_CONCEPT_MAP.get(normalized)
    if possible:
        return possible

    matched_key = _fuzzy_concept_match(normalized, list(SEC_CONCEPT_MAP))
    if matched_key:
        return SEC_CONCEPT_MAP[matched_key]

    return [concept]
