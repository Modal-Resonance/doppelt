import React from 'react';
import clsx from 'clsx';
import Link from '@docusaurus/Link';
import useBaseUrl from '@docusaurus/useBaseUrl';
import useDocusaurusContext from '@docusaurus/useDocusaurusContext';
import Layout from '@theme/Layout';
import Heading from '@theme/Heading';
import styles from './index.module.css';

function HeroBanner() {
  const { siteConfig } = useDocusaurusContext();
  return (
    <header className={clsx('hero hero--doppelt', styles.heroBanner)}>
      <div className="container">
        <img
          src={useBaseUrl('/img/wordmark-opt-a.svg')}
          alt={siteConfig.title}
          className={styles.heroLogo}
        />
        <p className="hero__subtitle">{siteConfig.tagline}</p>
        <div className={styles.buttons}>
          <Link
            className="button button--primary button--lg"
            to="/docs/getting-started/installation"
          >
            Get Started →
          </Link>
          <Link
            className="button button--secondary button--lg"
            to="/docs/reference/cli-reference"
          >
            CLI Reference
          </Link>
        </div>
      </div>
    </header>
  );
}

type FeatureItem = {
  title: string;
  description: string;
};

const features: FeatureItem[] = [
  {
    title: 'Multi-Database',
    description:
      'Works with PostgreSQL, MySQL, MariaDB, and SQLite. Define policies once in YAML and run them across all your connections.',
  },
  {
    title: 'Dry-Run First',
    description:
      'Audit your retention policies safely. Doppelt reports what would be deleted, encrypted, or masked — before touching a single row.',
  },
  {
    title: 'Encrypt & Mask',
    description:
      'Go beyond deletion. AES-256-GCM encryption preserves recoverability; masking strategies satisfy right-to-erasure requirements.',
  },
];

function FeatureCard({ title, description }: FeatureItem) {
  return (
    <div className={clsx('col col--4')}>
      <div className={styles.featureCard}>
        <Heading as="h3">{title}</Heading>
        <p>{description}</p>
      </div>
    </div>
  );
}

export default function Home(): JSX.Element {
  return (
    <Layout description="Open-source automated data retention with built-in privacy controls.">
      <HeroBanner />
      <main>
        <section className={styles.features}>
          <div className="container">
            <div className="row">
              {features.map((f, idx) => (
                <FeatureCard key={idx} {...f} />
              ))}
            </div>
          </div>
        </section>
      </main>
    </Layout>
  );
}
