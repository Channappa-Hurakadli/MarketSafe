import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
import numpy as np
import matplotlib
matplotlib.use('Agg') # Use a non-interactive backend for server environments
import matplotlib.pyplot as plt
import sys
import json
import os

def analyze_and_visualize(normal_file_path, anonymized_file_path, target_column, output_dir):
    try:
        # 1. Load Datasets
        normal_df = pd.read_csv(normal_file_path)
        anonymized_df = pd.read_csv(anonymized_file_path)

        if target_column not in normal_df.columns or target_column not in anonymized_df.columns:
            raise ValueError(f"Target column '{target_column}' not found in one of the datasets.")

        # 2. Preprocess Datasets
        normal_df = normal_df.loc[:, ~normal_df.columns.str.contains('^Unnamed')]
        anonymized_df = anonymized_df.loc[:, ~anonymized_df.columns.str.contains('^Unnamed')]
        
        # Drop columns that are not useful for general classification
        cols_to_drop = ['CustomerID', 'Age', 'Gender', 'Income', 'EmailOpens', 'PreviousPurchases']
        
        X_normal = normal_df.drop(columns=[target_column] + [col for col in cols_to_drop if col in normal_df.columns], errors='ignore')
        y_normal = normal_df[target_column]

        # In the anonymized file, some columns might be named differently or already dropped
        X_anonymized = anonymized_df.drop(columns=[target_column] + [col for col in cols_to_drop if col in anonymized_df.columns], errors='ignore')
        y_anonymized = anonymized_df[target_column]
        
        # Align columns after one-hot encoding might change them
        # This is a simple approach; more robust alignment might be needed
        common_cols = list(set(X_normal.columns) & set(X_anonymized.columns))
        X_normal = X_normal[common_cols]
        X_anonymized = X_anonymized[common_cols]

        numerical_features = X_normal.select_dtypes(include=np.number).columns.tolist()
        categorical_features = X_normal.select_dtypes(include=['object', 'category']).columns.tolist()

        # Create a preprocessor
        preprocessor = ColumnTransformer(
            transformers=[
                ('num', StandardScaler(), numerical_features),
                ('cat', OneHotEncoder(handle_unknown='ignore'), categorical_features)
            ],
            remainder='passthrough'
        )

        # 3. Define Models and Train
        models = {
            'Random Forest': RandomForestClassifier(random_state=42),
            'Logistic Regression': LogisticRegression(random_state=42, max_iter=1000),
            'Gradient Boosting': GradientBoostingClassifier(random_state=42)
        }
        results = {}

        # Train on Normal Data
        X_normal_train, X_normal_test, y_normal_train, y_normal_test = train_test_split(X_normal, y_normal, test_size=0.3, random_state=42)
        for name, model in models.items():
            pipeline = Pipeline(steps=[('preprocessor', preprocessor), ('classifier', model)])
            pipeline.fit(X_normal_train, y_normal_train)
            pred = pipeline.predict(X_normal_test)
            results[name] = {'normal_accuracy': accuracy_score(y_normal_test, pred)}

        # Train on Anonymized Data
        X_anonymized_train, X_anonymized_test, y_anonymized_train, y_anonymized_test = train_test_split(X_anonymized, y_anonymized, test_size=0.3, random_state=42)
        for name, model in models.items():
            pipeline = Pipeline(steps=[('preprocessor', preprocessor), ('classifier', model)])
            pipeline.fit(X_anonymized_train, y_anonymized_train)
            pred = pipeline.predict(X_anonymized_test)
            results[name]['anonymized_accuracy'] = accuracy_score(y_anonymized_test, pred)
        
        # 4. Generate and Save Visualizations
        labels = list(models.keys())
        normal_scores = [res['normal_accuracy'] for res in results.values()]
        anonymized_scores = [res['anonymized_accuracy'] for res in results.values()]
        
        # Dot Plot
        plt.figure(figsize=(12, 7))
        plt.plot(labels, normal_scores, 'o', color='darkblue', markersize=10, label='Original Dataset')
        plt.plot(labels, anonymized_scores, 'o', color='darkorange', markersize=10, label='Anonymized Dataset')
        for i, model_name in enumerate(labels):
            plt.plot([model_name, model_name], [normal_scores[i], anonymized_scores[i]], color='gray', linestyle='--', linewidth=1)
        plt.title('Model Accuracy Comparison: Original vs. Anonymized Data', fontsize=16)
        plt.ylabel('Accuracy Score', fontsize=12)
        plt.ylim(bottom=min(min(normal_scores), min(anonymized_scores)) - 0.05, top=1.0)
        plt.grid(axis='y', linestyle='--', alpha=0.7)
        plt.legend()
        plt.xticks(rotation=15)
        plt.tight_layout()
        dot_plot_path = os.path.join(output_dir, 'dot_plot.png')
        plt.savefig(dot_plot_path)
        plt.close()

        # Store results and paths in a final JSON object
        output_data = {
            "accuracy_scores": results,
            "dotPlotPath": f"/insights/{os.path.basename(output_dir)}/dot_plot.png"
        }
        
        # Print the JSON to stdout for Node.js to capture
        print(json.dumps(output_data))

    except Exception as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    if len(sys.argv) != 5:
        print("Usage: python performance_analyzer.py <normal_file_path> <anonymized_file_path> <target_column> <output_dir>", file=sys.stderr)
        sys.exit(1)
    
    analyze_and_visualize(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4])

