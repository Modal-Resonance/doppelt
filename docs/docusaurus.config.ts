import { themes as prismThemes } from 'prism-react-renderer';
import type { Config } from '@docusaurus/types';
import type * as Preset from '@docusaurus/preset-classic';

// `docusaurus start` runs in development mode, and `docusaurus build` in production mode.
const isDevelopment = process.env.NODE_ENV === 'development';

const config: Config = {
  title: 'Doppelt',
  tagline: 'Open-source automated data retention with built-in privacy controls',
  favicon: 'img/favicon-32x32.png',

  // Served by GitHub Pages under the repository's name.
  url: 'https://modal-resonance.github.io',
  baseUrl: '/doppelt/',

  organizationName: 'Modal-Resonance',
  projectName: 'doppelt',

  onBrokenLinks: 'throw',
  markdown: {
    // Renders ```mermaid code blocks as diagrams, through `@docusaurus/theme-mermaid`.
    mermaid: true,
    hooks: {
      onBrokenMarkdownLinks: 'warn',
    },
  },

  i18n: {
    defaultLocale: 'en',
    locales: ['en'],
  },

  themes: ['@docusaurus/theme-mermaid'],

  presets: [
    [
      'classic',
      {
        docs: {
          sidebarPath: './sidebars.ts',
          editUrl: 'https://github.com/Modal-Resonance/doppelt/tree/main/docs/',
          routeBasePath: 'docs',
          // The site is deployed only when a release is made, so the published site shows only
          // the versions in `versioned_docs/`. `docusaurus start` also shows the docs of the next
          // release, from `docs/`, to preview changes to them.
          // Docusaurus rejects options for a version it leaves out, so `current` is only
          // configured when it's included.
          includeCurrentVersion: isDevelopment,
          versions: isDevelopment ? { current: { label: 'Next (unreleased)', path: 'next' } } : {},
        },
        blog: false,
        theme: {
          customCss: './src/css/custom.css',
        },
      } satisfies Preset.Options,
    ],
  ],

  themeConfig: {
    colorMode: {
      defaultMode: 'dark',
      disableSwitch: false,
      respectPrefersColorScheme: true,
    },

    image: 'img/wordmark.png',

    navbar: {
      logo: {
        alt: 'Doppelt',
        src: 'img/wordmark-green.svg',
        srcDark: 'img/wordmark-green.svg',
        width: 120,
      },
      items: [
        {
          type: 'docSidebar',
          sidebarId: 'gettingStartedSidebar',
          position: 'left',
          label: 'Getting Started',
        },
        {
          type: 'docSidebar',
          sidebarId: 'userGuideSidebar',
          position: 'left',
          label: 'User Guide',
        },
        {
          type: 'docSidebar',
          sidebarId: 'referenceSidebar',
          position: 'left',
          label: 'Reference',
        },
        {
          type: 'docSidebar',
          sidebarId: 'contributingSidebar',
          position: 'left',
          label: 'Contributing',
        },
        {
          type: 'docsVersionDropdown',
          position: 'right',
        },
        {
          href: 'https://github.com/Modal-Resonance/doppelt',
          label: 'GitHub',
          position: 'right',
        },
      ],
    },

    footer: {
      style: 'dark',
      links: [
        {
          title: 'Docs',
          items: [
            { label: 'Getting Started', to: '/docs/getting-started/installation' },
            { label: 'CLI Reference',   to: '/docs/reference/cli-reference' },
          ],
        },
        {
          title: 'Project',
          items: [
            { label: 'GitHub',   href: 'https://github.com/Modal-Resonance/doppelt' },
            { label: 'Issues',   href: 'https://github.com/Modal-Resonance/doppelt/issues' },
            { label: 'Releases', href: 'https://github.com/Modal-Resonance/doppelt/releases' },
          ],
        },
      ],
      copyright: `Copyright © ${new Date().getFullYear()} Doppelt contributors. Built with Docusaurus.`,
    },

    prism: {
      theme: prismThemes.github,
      darkTheme: prismThemes.dracula,
      additionalLanguages: ['bash', 'yaml'],
    },
  } satisfies Preset.ThemeConfig,
};

export default config;
