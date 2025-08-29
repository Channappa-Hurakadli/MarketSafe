import pandas as pd
import numpy as np
import math
import re
import hashlib
import sys
import os

def anonymize_dataset_full(input_path, output_path):
    """
    This function contains all the logic from your Jupyter Notebook,
    encapsulated to run on the specified input and output files.
    """
    # --- All helper functions from your notebook are nested here ---
    def generalize_integer_column_auto(series):
        if not pd.api.types.is_integer_dtype(series):
            # Return non-integer series as is, without raising an error
            return series
        n = len(series)
        if n == 0: return series
        data_min = series.min()
        data_max = series.max()
        data_range = data_max - data_min
        if data_range == 0: return pd.Series([f"{data_min}-{data_min}"] * n, index=series.index)
        num_bins = math.ceil(1 + math.log2(n)) if n > 1 else 1
        bucket_size = math.ceil(data_range / num_bins) if num_bins > 0 else 1
        if bucket_size == 0: bucket_size = 1
        def to_bucket(val):
            start = int(((val - data_min) // bucket_size) * bucket_size + data_min)
            end = int(start + bucket_size - 1)
            return f"{start}-{end}"
        return series.apply(to_bucket)

    def check_l_diversity_from_csv(df_input, sensitive_col='EmailOpens', l=2):
        df = df_input.copy()
        range_pattern = re.compile(r'^\s*\d+\s*-\s*\d+\s*$')
        generalized_cols = [col for col in df.columns if df[col].astype(str).apply(lambda x: bool(range_pattern.match(x))).any()]
        string_cols = [col for col in df.select_dtypes(include=['object']).columns if col not in generalized_cols and col != sensitive_col]
        quasi_identifiers = generalized_cols + string_cols
        
        if not quasi_identifiers:
            return df # No quasi-identifiers to group by

        # This function will now be used to suppress data that violates l-diversity
        grouped = df.groupby(quasi_identifiers)
        for _, group_indices in grouped.groups.items():
            group = df.loc[group_indices]
            if group[sensitive_col].nunique() < l:
                df.loc[group_indices, sensitive_col] = "[SUPPRESSED_L-DIVERSITY]"
        return df

    def guess_column_type(series):
        col_name = series.name.lower()
        values = series.dropna()
        if pd.api.types.is_integer_dtype(values): return 'integer'
        if pd.api.types.is_float_dtype(values): return 'float'
        if any(keyword in col_name for keyword in ['date', 'time', 'year', 'month', 'day']): return 'datetime'
        if any(keyword in col_name for keyword in ['flag', 'is_', 'has_', 'bool', 'binary']): return 'boolean'
        if pd.api.types.is_object_dtype(values):
            unique_ratio = values.nunique() / len(values) if len(values) > 0 else 0
            if unique_ratio < 0.1: return 'categorical'
            else: return 'text'
        return 'unknown'

    def classify_attribute(series):
        col_name = series.name.lower()
        if 'id' in col_name: return 'Quasi-Identifier'
        sensitive_keywords = ['ssn', 'socialsecurity', 'creditcard', 'password', 'phone', 'health', 'medical', 'salary', 'income']
        # Note: 'platform' and 'tool' are removed to prevent them from being masked
        quasi_identifier_keywords = ['age', 'dob', 'dateofbirth', 'zipcode', 'postalcode', 'city', 'state', 'gender', 'race', 'ethnicity']
        if any(keyword in col_name for keyword in sensitive_keywords): return 'Sensitive'
        if any(keyword in col_name for keyword in quasi_identifier_keywords): return 'Quasi-Identifier'
        return 'Normal'

    def mask_sensitive_column(series):
        return pd.Series(["isConfid"] * len(series), index=series.index)

    def pseudonymize_customer_ids(series):
        unique_ids = series.unique()
        pseudonym_map = {real_id: f"CUST{idx:04d}" for idx, real_id in enumerate(unique_ids, start=1)}
        return series.map(pseudonym_map)

    def encode_gender_column(series):
        # Convert to string first to handle potential non-string data
        return series.astype(str).str.strip().str.lower().map({'male': 1, 'female': 0})

    def reversible_perturb(series, noise_level=0.05):
        std_dev = series.std()
        if pd.isna(std_dev) or std_dev == 0: return series # Return if no deviation
        noise = np.random.normal(0, noise_level * std_dev, len(series))
        return series + noise

    def generalize_integer_column_fixed_bin(series, bin_size=5):
        if not pd.api.types.is_integer_dtype(series):
            return series
        n = len(series)
        if n == 0: return series
        data_min = series.min()
        data_max = series.max()
        if data_min == data_max: return pd.Series([f"{data_min}-{data_min}"] * n, index=series.index)
        def to_bucket(val):
            start = int(((val - data_min) // bin_size) * bin_size + data_min)
            end = int(start + bin_size - 1)
            return f"{start}-{end}"
        return series.apply(to_bucket)

    def remove_unnamed_columns(df):
        return df.loc[:, ~df.columns.str.contains('^Unnamed', case=False)]
    
    # --- Main Workflow ---
    try:
        df = pd.read_csv(input_path)
        df = remove_unnamed_columns(df)

        # K-Anonymity Phase
        types = {col: guess_column_type(df[col]) for col in df.columns}
        classification = {col: classify_attribute(df[col]) for col in df.columns}

        for col in df.columns:
            col_class = classification.get(col)
            col_type = types.get(col)

            if col_class in ['Quasi-Identifier', 'Sensitive']:
                if col_type == 'integer':
                    if col == "CustomerID":
                        df[col] = pseudonymize_customer_ids(df[col])
                    else:
                        df[col] = generalize_integer_column_auto(df[col])
                elif col_type == 'categorical' and col in ["AdvertisingPlatform", "AdvertisingTool"]:
                    # This rule is being overridden by the new classification logic, but kept for reference
                    pass
            elif col.lower() == 'gender':
                df[col] = encode_gender_column(df[col])
            elif col_type == 'float':
                df[col] = reversible_perturb(df[col])
            elif col.lower() == 'previouspurchases':
                df[col] = generalize_integer_column_fixed_bin(df[col])
        
        # L-Diversity Phase
        df = check_l_diversity_from_csv(df, sensitive_col='EmailOpens')

        df.to_csv(output_path, index=False)
        print(f"Anonymization complete. Output saved to {output_path}")

    except Exception as e:
        print(f"Error during anonymization: {e}", file=sys.stderr)
        sys.exit(1)


# --- Script Entry Point ---
if __name__ == "__main__":
    # This block is executed when the script is run from the command line
    if len(sys.argv) != 3:
        print("Usage: python anonymize.py <input_filepath> <output_filepath>", file=sys.stderr)
        sys.exit(1)
    
    input_file = sys.argv[1]
    output_file = sys.argv[2]
    
    # Run the main anonymization function with the provided file paths
    anonymize_dataset_full(input_file, output_file)
