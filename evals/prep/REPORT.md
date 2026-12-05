# Interview prep eval

Model `claude-haiku-5-5`, run 2026-12-05 09:22 UTC. Fictional job descriptions and resume (evals/jdfit/data.py).

- packs valid: 10/10
- packs with every group: 10/10
- resume line ids that do not exist (raw answers): 0
- role questions whose reason shares words with the JD: 60/69
- questions step seconds: median 14.5, max 16.4
- tokens per pack (mean): in 1921, out 2813
- company briefs with sections: 3/3; with sources: 3/3
- web searches per brief: [3, 3, 3]; brief seconds: [10.6, 21.7, 19.6]
- briefs that failed, and how the call ended: []
- input tokens per brief: [35381, 50698, 45519]

## Company briefs

### Zoho
- **What they do**: Not found in public sources.
- **Products and customers**: Not found in public sources.
- **Size and stage**: Not found in public sources.
- **Recent news**: Not found in public sources.
- **Hiring and interviews**: Not found in public sources.
- source: https://www.glassdoor.sg/Interview/Zoho-Product-Manager-Interview-Questions-EI_IE328604.0,4_KO5,20.htm
- source: https://www.glassdoor.com/Interview/Zoho-Product-Manager-Interview-Questions-EI_IE328604.0,4_KO5,20.htm
- source: https://www.glassdoor.co.in/Interview/Zoho-Product-Manager-Interview-Questions-EI_IE328604.0,4_KO5,20.htm
- source: https://www.glassdoor.co.in/Interview/Zoho-Product-Designer-Interview-Questions-EI_IE328604.0,4_KO5,21.htm
- source: https://business.beyondtools.com/beta-media/zoho-product-marketer-interview-process-and-pdf-guide-1764799073
- source: https://www.glassdoor.co.in/Interview/Zoho-Product-Marketing-Interview-Questions-EI_IE328604.0,4_KO5,22.htm
- source: https://www.glassdoor.co.in/Interview/Zoho-Product-Marketing-Associate-Interview-Questions-EI_IE328604.0,4_KO5,32.htm
- source: https://www.glassdoor.com/Interview/Zoho-Product-Marketing-Associate-Interview-Questions-EI_IE328604.0,4_KO5,32.htm

### Freshworks
- **What they do**: Freshworks, founded in 2010 and publicly traded as NASDAQ: FRSH, builds software-as-a-service products for customer and employee service teams. Its platform centers on AI-enabled customer and employee service experiences.
- **Products and customers**: Its products include Freshdesk for customer support and Freshservice for IT and employee service management, with Freshsales for CRM and Freshchat for messaging. An older company page names American Express, Bridgestone, Databricks, Fila, Nucor, and Sony among its customers.
- **Size and stage**: A TrueUp profile puts headcount at about 5,000 people, while a ZoomInfo profile gives a range of 1K to 5K employees, so sources disagree. The company is listed on Nasdaq under FRSH.
- **Recent news**: Freshworks reported total revenues of $245.4 million for the third quarter of 2026, representing 14% year-over-year growth. After the quarter closed, it reached over $1 billion in annual recurring revenue.
- **Hiring and interviews**: A TrueUp profile lists about 100 open jobs. No public details on the interview process or Product Manager hiring were found in public sources.
- source: https://www.zoominfo.com/c/freshworks-inc/345992952
- source: https://www.trueup.io/co/freshworks
- source: https://www.linkedin.com/company/freshworks-inc/
- source: https://www.financecharts.com/stocks/FRSH/profile
- source: https://pitchbook.com/profiles/company/53432-65
- source: https://tracxn.com/d/companies/freshworks/__sdAZPpDewSJI0KHSB8Kbvoh4RqMCxNc5877OX-oMnfI
- source: https://factrail.ai/organizations/freshworks
- source: https://corpdigest.com/company/freshworks

### Infosys
- **What they do**: Infosys, founded in 1981, provides consulting, technology, outsourcing and digital services and software, with its registered office in Bengaluru (SEC Form 20-F; BCC Research profile).
- **Products and customers**: Its named offerings include NIA, an AI-powered automation platform, Panaya SaaS solutions, EdgeVerse intelligent process automation, Finacle digital banking solutions, and Skava, and it serves clients in manufacturing, finance, insurance and other sectors (BCC Research profile).
- **Size and stage**: It is listed on the NYSE and Indian exchanges and had a market capitalization of about $72.35 billion according to BCC Research; headcount and revenue figures were not found in public sources.
- **Recent news**: Not found in public sources.
- **Hiring and interviews**: Not found in public sources.
- source: https://www.sec.gov/Archives/edgar/data/0001067491/000156459018016985/infy-20f_20180331.htm
- source: https://www.bccresearch.com/company-index/profile/infosys-ltd
- source: https://www.sec.gov/Archives/edgar/data/0001067491/000106749110000046/exv99w11.htm
- source: https://www.sec.gov/Archives/edgar/data/1067491/000156459019022837/infy-20f_20190331.htm
- source: https://www.sec.gov/Archives/edgar/data/0001067491/000106749113000008/index.htm
- source: https://www.sec.gov/Archives/edgar/data/1067491/000156459021032573/infy-20f_20210331.htm
- source: https://www.sec.gov/Archives/edgar/data/1067491/000095017023028187/infy-20230331.htm
- source: https://www.sec.gov/Archives/edgar/data/1067491/000156459022023521/infy-20f_20220331.htm

## Questions (for the human read)

### ai-pm-genai
- [role] Walk me through how you would take the copilot from discovery to launch, including how you would decide what it should answer and what it should refuse. (why: The job description says 'You will own our LLM-powered copilot from discovery to launch', so the interviewer will probe end-to-end ownership.; line: L2)
- [role] How do you write evals for an LLM feature, and how do you measure hallucination and retrieval quality? (why: The job description requires 'ability to write evals and reason about hallucination and retrieval quality'.; line: L4)
- [role] Tell me about a RAG feature you shipped. How did you chunk, retrieve and evaluate it? (why: The job description requires having 'shipped at least one LLM/RAG feature to production', and the interviewer will want specifics.; line: L3)
- [role] How do you work with engineers on architecture decisions such as APIs and vector databases? (why: The job description asks for 'comfort working with engineers on architecture (APIs, vector databases)'.; line: L5)
- [role] How would you use SQL and product analytics to decide whether the copilot is working in production? (why: The job description lists 'strong data skills (SQL, product analytics)' as a must-have.; line: L7)
- [role] Walk me through a migration or launch where you owned the test strategy and release checks. (why: The job description expects you to take the copilot to launch, and the interviewer will test how you manage release risk.; line: L6)
- [behavioural] Tell me about a time an AI feature gave wrong answers in production. What did you do? (why: The job description stresses reasoning about hallucination, so the interviewer will likely ask how you handle failures.; line: L4)
- [behavioural] Describe a time you disagreed with engineering or leadership about priorities. (why: Ownership of a copilot across engineers and stakeholders implies frequent trade-offs, and the interviewer will test your judgement.; line: L10)
- [behavioural] Tell me about a time you led a cross-functional team without direct authority. (why: The job requires working with engineers, and the interviewer will test how you lead people you do not manage.; line: L10)
- [behavioural] Tell me about a time you turned an ambiguous problem into a clear recommendation. (why: The role starts at discovery, so the interviewer will want to hear how you handle ambiguity.; line: L14)
- [company] Why do you want to work on GenAI at Zoho specifically? (why: The company brief has no public facts, so the interviewer will expect a clear, general motivation for this role.; line: L1)
- [company] What do you know about our products and customers? (why: The company brief found no public information, so the interviewer will check how much you researched.; line: none)
- [company] How would you position a GenAI copilot for B2B SaaS customers who are wary of data privacy? (why: The role is for a Series B B2B SaaS product, and the interviewer will test your market and trust thinking.; line: L3)
- [gaps] Do you have experience as a product manager at a Series B startup or with 0-to-1 products? (why: The job description lists '0 to 1 experience' and 'startup founding-team experience' as nice-to-haves, and the resume does not show a startup founding role.; line: L2)
- [gaps] Your background is in services and marketplaces. How does that prepare you for a pure SaaS product? (why: The job description lists 'B2B SaaS background' as nice-to-have, and the resume shows B2B SaaS only partly.; line: L5)
- [gaps] Do you have an engineering background, and how deep is your technical knowledge of model architecture? (why: The job description lists 'engineering degree' as nice-to-have, and the interviewer may test how deep your model knowledge goes.; line: L18)
- [gaps] Have you fine-tuned or trained models yourself? (why: The resume shows LLM application work and prompt and eval design, but not model training, which the interviewer may probe.; line: L16)
- [ask_them] How is success for the copilot measured today, and which eval metrics does the team trust most? (why: The job description requires writing evals, so asking how the team measures quality shows you can work on this from day one.; line: none)
- [ask_them] How does the product team work with the ML and platform engineers on architecture decisions? (why: The job description stresses working with engineers on architecture (APIs, vector databases), so the answer shows how the role runs day to day.; line: none)
- [ask_them] What does the first six months look like for the person in this role, and what is the biggest open problem on the copilot? (why: The role owns the copilot from discovery to launch, so asking about its current state shows you are thinking about ownership.; line: none)

### technical-pm-platform
- [role] Walk me through how you would own the internal platform services roadmap for Freshworks' API surface, from discovery to release. (why: The job description requires you to 'own internal platform services and public REST APIs', so the interviewer will probe how you run that end to end.; line: L5)
- [role] How do you write a technical spec for a backend or API change so that engineers can build from it without a long clarification loop? (why: The job description requires 'ability to read code and write technical specs', and this is a standard check of that skill.; line: L5)
- [role] Tell me about a data migration you owned. How did you define success and avoid data loss? (why: The job description lists 'data migration or data-quality ownership' as a requirement, so expect a direct question on it.; line: L6)
- [role] How do you set test strategy and release quality criteria for a backend product before a release goes out? (why: The preferred qualifications name 'test strategy and release quality', and the interviewer will want to hear how you approach it.; line: L6)
- [role] Have you worked hands-on with AWS services, and how did you use them in a product? (why: The job description requires 'working with AWS', so the interviewer will check your depth beyond stakeholder work.; line: L17)
- [role] How comfortable are you writing Python or SQL to answer product questions or validate data? (why: The preferred qualifications list 'Python or SQL hands-on', so the interviewer may ask you to walk through a query or script.; line: L7)
- [role] Tell me about a time you shipped a backend or API product. What did you learn about versioning and backward compatibility? (why: The job description requires 'experience shipping backend/API products', so expect a question on a specific launch.; line: L5)
- [behavioural] Describe a time you disagreed with engineering about scope or timing. How did you resolve it? (why: A Technical PM at Freshworks works across platform engineering, so the interviewer will test how you handle tension with engineers.; line: L10)
- [behavioural] Tell me about a time you led a cross-functional team without direct authority. (why: The role depends on coordinating platform, design and operations, so the interviewer will look for evidence of influence.; line: L10)
- [behavioural] Describe a product decision you made with incomplete data. How did you decide and what happened? (why: The job involves making platform decisions under ambiguity, and the interviewer will want to see judgement.; line: L4)
- [behavioural] Tell me about a time a launch went wrong. What did you do? (why: Release quality is a preferred requirement, so the interviewer will probe how you handle failures.; line: L6)
- [company] Why do you want to work on platform and API products at Freshworks specifically? (why: The company brief says Freshworks builds SaaS products for customer and employee service teams, so the interviewer will expect you to connect your interest to that focus.; line: L1)
- [company] How would you see the platform serving products like Freshdesk and Freshservice together? (why: The brief names Freshdesk, Freshservice, Freshsales and Freshchat, so the interviewer will check whether you understand a shared platform across products.; line: L17)
- [company] What do you know about Freshworks' AI-enabled service direction, and where could a platform PM add value? (why: The brief says the platform centres on AI-enabled customer and employee service experiences, so the interviewer may test your awareness of it.; line: L3)
- [company] Freshworks reported 14% year-over-year revenue growth and passed $1 billion in ARR. How would you think about platform priorities in that context? (why: The brief's recent news gives these figures, and the interviewer may ask how you would prioritise at that scale.; line: L10)
- [company] Freshworks lists customers such as American Express and Sony on its older company page. How would you design APIs for enterprise customers at that scale? (why: The brief names large enterprise customers, so the interviewer may ask how you would serve them through public APIs.; line: L5)
- [gaps] You have not described owning a platform with thousands of enterprise API consumers. How would you handle that? (why: The job description asks for 'experience shipping backend/API products', and your resume shows API work at a smaller partner scale (140 integration partners).; line: L5)
- [gaps] Your resume does not show you owning internal platform services. What is your experience there? (why: The job description says 'own internal platform services', and the resume shows product ownership of customer-facing features more than internal services.; line: L17)
- [gaps] Have you worked in Mumbai or in an India-based product team before? (why: The job is based in Mumbai, and the resume does not state location history or local team experience.; line: L18)
- [gaps] Your resume does not mention a formal PM title for the full five years. How do you see your PM experience against the 2-5 year requirement? (why: The job requires '2-5 years as PM or technical PM', and the resume describes about 5 years across several roles including consulting.; line: L1)
- [ask_them] How does the platform team split ownership between internal services and public APIs, and who makes the final call on API changes? (why: The job description pairs internal platform services with public REST APIs, so the split of responsibility is a fair thing to clarify.; line: none)
- [ask_them] How does the team measure release quality today, and what would success look like in the first six months? (why: The job description lists test strategy and release quality as preferred, so asking about current measures shows you take that seriously.; line: none)
- [ask_them] Which data migrations or data-quality efforts are planned for the next year, and what constraints do they face? (why: The job description requires data migration or data-quality ownership, so the upcoming work is likely central to the role.; line: none)

### fintech-lending-pm
- [role] Walk me through how you would own the merchant credit journey for SME lending, from application to disbursal. (why: The job description says 'Own the merchant credit journey', so the interviewer will expect a clear end-to-end ownership view.; line: none)
- [role] Tell me about a time you improved a funnel or conversion using data. (why: The must-have requirement is 'experience improving funnels and conversion with data'.; line: L7)
- [role] How would you work with risk, operations and engineering on a product change that affects credit decisions? (why: The must-have requirement is 'work with risk, ops and engineering'.; line: L12)
- [role] How do you run experiments and decide what to ship when the data is noisy? (why: The role involves conversion improvement, and the resume shows A/B testing experience the interviewer will probe.; line: L11)
- [role] Describe a B2B product you have built and how you handled integrations or customer adoption. (why: The must-have requirement is 'B2B or fintech product experience'.; line: L5)
- [role] Have you worked on a product with a regulated or financial workflow, such as invoicing, payments or ledgers? (why: The job is for an NBFC-backed fintech, so the interviewer will check for financial-workflow exposure.; line: L6)
- [role] How would you use AI or GenAI in a lending product, given the risk constraints? (why: The brief names Infosys AI offerings such as NIA, and the candidate's resume is focused on GenAI products.; line: L4)
- [behavioural] Tell me about a time you managed stakeholders with conflicting priorities. (why: The must-have requirement is 'stakeholder management'.; line: L10)
- [behavioural] Tell me about a time you had to influence a decision without authority. (why: Product roles in lending depend on cross-functional influence, and the interviewer will test this.; line: L14)
- [behavioural] Describe a time a launch went wrong or a metric moved the wrong way. What did you do? (why: Product interviews commonly test ownership under failure, and the job asks for ownership of a live journey.; line: L4)
- [behavioural] How did you improve the quality of a supply or partner base? (why: The interviewer may connect partner quality to SME merchant quality in lending.; line: L9)
- [company] Why do you want to work at Infosys, and why this SME lending role in particular? (why: The brief describes Infosys as a consulting, technology and digital services firm, and the role is an NBFC-backed fintech product, so the interviewer will test fit.; line: L13)
- [company] Infosys offers Finacle digital banking solutions. How would you think about this role's relationship to banking technology? (why: The brief names Finacle among Infosys's products, so the interviewer may ask how you see the fit.; line: L13)
- [company] Infosys serves clients in finance and insurance. What would you want to learn about these clients before shaping the lending roadmap? (why: The brief says Infosys serves clients in finance and insurance sectors, which the interviewer may use to test market understanding.; line: L13)
- [gaps] Do you have hands-on experience with credit underwriting? (why: Nice to have: 'knowledge of credit underwriting'. The resume does not show this.; line: none)
- [gaps] Have you worked with bureau data or GST data? (why: Nice to have: 'bureau data, GST data'. The resume shows neither.; line: none)
- [gaps] Have you used CRM or collections tooling? (why: Nice to have: 'experience with CRM or collections tooling'. The resume does not name any such tool.; line: none)
- [gaps] Have you owned a lending or credit product end to end, with the P&L and risk metrics that come with it? (why: The must-have requirement is '3+ years in product' and the resume shows product work but not lending products.; line: L1)
- [ask_them] How does the product team split ownership of credit decisions between product, risk and engineering? (why: The job requires working with risk, ops and engineering, so this question shows you understand the operating model.; line: none)
- [ask_them] Which conversion and credit metrics does the team review each week, and how are they set? (why: The role centres on funnels, conversion and the credit journey, so the metrics show what success looks like.; line: none)
- [ask_them] How is the SME lending product positioned within the NBFC partnership, and what does the roadmap look like for the next year? (why: The job description says the product is NBFC-backed, and the brief has no details on the partnership or roadmap.; line: none)
- [ask_them] What does success look like in the first six months in this role? (why: A standard closing question that lets you test expectations against the must-have requirements.; line: none)

### marketplace-pm
- [role] How would you design an incentive programme to improve the reliability of service partners on our marketplace? (why: The job requires 'experience designing incentive or quality programmes for partners', so the interviewer will probe this directly.; line: L9)
- [role] Which metrics would you track to tell whether the supply side of the marketplace is healthy, and how would you act on them? (why: The job asks for 'strong metrics orientation (retention, repeat rate)', so expect a question on the partner-side metric tree.; line: L11)
- [role] How have you led a cross-functional team of engineers, designers and operations people toward a shared goal? (why: The job requires 'leading cross-functional pods', and the interviewer will check how you run mixed teams.; line: L10)
- [role] How do you decide which partner-side features to build first when operations, engineering and partners all want different things? (why: The job calls for owning the partner side of a two-sided marketplace, which means prioritising across competing stakeholders.; line: L8)
- [role] How would you use AI features to improve the experience for partners or customers on a consumer marketplace? (why: The nice-to-have asks for 'AI features in consumer apps', and the interviewer may want to see your current GenAI work applied to a marketplace.; line: L3)
- [role] How do you measure whether an AI feature is working well enough to ship? (why: The job's AI nice-to-have and its metrics orientation together make evaluation design a likely topic.; line: L4)
- [role] Tell me how you have used SQL and funnel analysis to find where users drop off and what to change. (why: Metrics orientation is a must-have, so the interviewer will probe your hands-on analysis skills.; line: L7)
- [role] How would you design partner onboarding and verification so that quality is protected without slowing supply growth? (why: The job asks for partner-side quality, and onboarding with verification is a central part of that.; line: L12)
- [behavioural] Tell me about a time a partner incentive you designed had unintended effects. (why: The job asks for experience designing incentive programmes, and interviewers often test for learning from failure.; line: L9)
- [behavioural] Describe a time you had to make a decision with incomplete or ambiguous data. (why: The brief lists no company facts, so the interviewer will likely test how you handle ambiguity more generally.; line: L14)
- [behavioural] Tell me about a time you disagreed with engineering or operations about a launch. (why: Leading cross-functional pods requires managing disagreement, and the interviewer will want evidence of how you handle it.; line: L6)
- [behavioural] Tell me about a project where you owned an integration or platform work end to end. (why: The role asks for a PM who can work across technical and business teams, so the interviewer may probe platform experience.; line: L5)
- [behavioural] Describe a time you changed a team's direction because the data showed something different from what they expected. (why: Metrics orientation is a must-have, and the interviewer will want evidence that data changed your decisions.; line: L11)
- [company] Why do you want to work on a consumer services marketplace in Gurugram? (why: The brief found no public information about the company, so the interviewer will expect you to explain your own motivation for this type of business.; line: L8)
- [company] What do you know about our market, and how would you position us against competitors? (why: No company information was found, so the interviewer will test whether you can reason about the market from first principles.; line: L13)
- [gaps] You have not worked on a consumer marketplace before, so how would you ramp up on our supply-side problems? (why: The job requires '2+ years PM experience in marketplaces or consumer apps', and the resume shows a marketplace only through L8, which is a services marketplace.; line: L8)
- [gaps] Your recent work is B2B and GenAI. How do you see that transferring to consumer apps? (why: The job asks for consumer app experience, and the resume is mostly B2B SaaS and consulting, so the interviewer may probe this gap.; line: L1)
- [gaps] Tell me about your experience with recommendation or matching systems. (why: The role is about the partner side of a marketplace, and matching is a common requirement, but the resume does not show matching work.; line: L11)
- [ask_them] How do you currently define a healthy partner on the supply side, and which metric matters most to the team? (why: The job stresses metrics such as retention and repeat rate, so asking how they measure partner health shows you understand the role.; line: none)
- [ask_them] What does the product team's current pod structure look like, and where does supply-side work sit within it? (why: The job requires leading cross-functional pods, so understanding the team structure helps you judge the fit.; line: none)
- [ask_them] Where is the company in its AI roadmap, and would AI features for partners or customers be a priority for this role? (why: The job lists AI features in consumer apps as a nice-to-have, so asking about it shows interest and clarifies scope.; line: none)
- [ask_them] What is the biggest supply-side problem the team expects to solve in the next two quarters? (why: Asking about near-term priorities helps you understand the job's scope and lets you show you have thought about the problem.; line: none)

### sr-ai-pm-10y
- [role] Walk me through how you would evaluate an LLM-based product before and after launch. (why: The job asks for AI/ML platform product leadership, and the resume's strongest AI evidence is the eval programme for the copilot.; line: L4)
- [role] How did you design the architecture and product scope for your RAG support copilot? (why: The job centres on AI/ML platform products, and the resume describes a RAG system built on OpenAI API and pgvector.; line: L3)
- [role] How would you prioritise a roadmap for an AI platform serving many internal and external teams? (why: The role is a Principal PM for an AI platform, and the resume shows roadmapping and OKR work but at smaller scale.; line: L10)
- [role] Have you written API specifications for developers? How did you drive adoption? (why: A platform PM role typically requires developer-facing product work, and the resume shows API ownership.; line: L5)
- [role] Tell me about a large data migration you owned. How did you protect data integrity? (why: Platform roles often involve reliability and migration risk, and the resume shows a migration with zero breaks.; line: L6)
- [role] How do you use data to decide what to build? Give an example. (why: The job expects data-driven product decisions, and the resume shows analytics and experimentation work.; line: L7)
- [role] Describe an A/B experiment you ran and what you learned from it. (why: The job expects product experimentation discipline, and the resume shows A/B testing in Amplitude.; line: L11)
- [behavioural] Tell me about a time you had to align engineering, design and operations on a difficult decision. (why: The job needs cross-functional leadership, and the resume shows leading a pod of 14 across functions.; line: L10)
- [behavioural] Tell me about a time you worked with a risk or compliance team on a launch. (why: Enterprise AI platforms require risk governance, and the resume shows partnering with risk on KYC checks.; line: L12)
- [behavioural] Tell me about a time an AI feature underperformed. What did you do? (why: The role centres on AI products, and the resume shows work reducing wrong answers from 9% to 3%.; line: L4)
- [behavioural] Describe a time you had to make a decision with incomplete or ambiguous information. (why: Principal PM roles require handling ambiguity, and the resume shows turning ambiguous client questions into recommendations.; line: L14)
- [behavioural] Tell me about a time you changed a partner or customer behaviour through incentives. (why: The job values product judgement across marketplace and ecosystem dynamics, and the resume shows partner incentive design.; line: L9)
- [behavioural] How did you handle a time you disagreed with engineering leadership on scope or timing? (why: Principal PMs must influence senior technical stakeholders, and the job describes a platform team environment.; line: L6)
- [behavioural] Tell me about a time you took a product from zero to production. (why: The job requires shipping AI/ML platform products, and the resume shows a copilot taken to production.; line: L2)
- [company] Why do you want to work at a global enterprise software company in Bengaluru on an AI platform? (why: The company brief found no public information, so the question is general and the candidate should ask about the company directly.; line: L3)
- [company] What do you know about our AI platform strategy and the customers it serves? (why: The interviewer will likely test preparation, and the company brief returned nothing, so the candidate has no public facts to cite.; line: none)
- [company] How would you position an AI platform against competing vendors? (why: The job asks for a Principal PM on an AI platform, and the resume shows competitive analysis of 12 vendors.; line: L13)
- [gaps] You need 10+ years of product management and 5+ years leading AI/ML platform products. Your experience looks shorter and more recent. How do you respond to that? (why: The job requires '10+ years of product management, including 5+ years leading AI/ML platform products', while the resume shows about 5 years of full-time experience (L1) and GenAI work only recently.; line: L1)
- [gaps] Have you ever managed a team of product managers? (why: The job lists 'experience managing a team of PMs' as a must-have, and the resume shows no direct people management of PMs.; line: L10)
- [gaps] Tell me about a product you took to $50M+ ARR. What was your role in that growth? (why: The job requires a 'track record of products with $50M+ ARR', and no resume line gives revenue figures.; line: none)
- [gaps] Describe your experience with enterprise sales cycles. How did you work with sales teams on large deals? (why: The job requires 'deep enterprise sales cycle experience', and the resume's customers are mainly SMEs and marketplace partners.; line: L14)
- [ask_them] Which AI platform products are you most focused on in the next 12 months, and what does success look like? (why: The role is for a Principal PM on an AI platform, so the interviewer's priorities define the job.; line: none)
- [ask_them] How is the Principal PM team structured, and how many PMs would I manage? (why: The job requires experience managing a team of PMs, so the scope of that responsibility matters.; line: none)
- [ask_them] How does the team measure the business impact of AI features, such as cost, quality and enterprise adoption? (why: The job requires a track record of products with $50M+ ARR, so the interviewer will care about how impact is measured.; line: none)

### ml-scientist
- [role] Walk me through how you would fine-tune an open-weight language model for a domain-specific NLP task in PyTorch. (why: The job requires '4+ years training and fine-tuning deep learning models in PyTorch', so the interviewer will test hands-on modelling depth.; line: none)
- [role] How would you set up a distributed training run across multiple GPUs, and what would you check when it underperforms? (why: The job asks for 'experience with distributed training on GPUs', which the resume does not show.; line: none)
- [role] How do you evaluate an LLM system so you can tell whether a change really improved it? (why: The role centres on applied NLP evaluation, and you have run an offline eval programme for a production copilot.; line: L4)
- [role] Tell me how you designed the retrieval side of your RAG system: chunking, embeddings and ranking. (why: The job asks for applied NLP work, and the resume names RAG with pgvector over 18K help-centre chunks.; line: L3)
- [role] Have you worked on RLHF or preference tuning, and how would you collect preference data for it? (why: The nice-to-have list names 'RLHF experience', which the resume does not show.; line: none)
- [behavioural] Tell me about a time you had to push back on a launch because quality was not good enough. (why: Senior applied roles weigh judgement on quality trade-offs, and your copilot work involved weekly hallucination reviews with engineering.; line: L4)
- [behavioural] Describe a project where the requirements were ambiguous and you had to define the success metric yourself. (why: Applied scientist roles expect you to frame open-ended problems, and your resume shows defining metrics in ambiguous settings.; line: L11)
- [behavioural] Tell me about a time you worked with engineers and researchers who disagreed with your approach. (why: The role is cross-functional at an AI lab, and your resume shows leading a 14-person pod.; line: L10)
- [company] Why do you want to work on applied NLP research at this lab rather than in a product role? (why: The candidate's background is product management and the role is a research-adjacent scientist position, so the interviewer will probe motivation.; line: L2)
- [company] What do you know about this lab's AI products and the market it serves? (why: The company brief found nothing in public sources, so you cannot rely on prepared facts about the company.; line: none)
- [gaps] You have a PhD or MS requirement. Do you have a graduate degree and publications at NeurIPS or ACL? (why: The job lists 'PhD or MS in Computer Science/ML' and 'publications at top ML venues (NeurIPS, ACL)' as must-haves, and the resume shows a B.E. in Computer Engineering and no publications.; line: L18)
- [ask_them] Which of your current NLP models are trained in-house, and what does the typical training and fine-tuning stack look like? (why: The job requires PyTorch fine-tuning and GPU training, so you need to know how much hands-on modelling the role involves.; line: none)
- [ask_them] How does the team measure whether a model is ready to ship, and who owns that decision? (why: The role is applied and senior, so the interviewer will expect you to care about release criteria and ownership.; line: none)

### hardware-pm
- [role] Walk me through how you would plan a chip tape-out cycle from requirements to silicon sign-off as the product owner. (why: The job requires 'experience with chip tape-out cycles and silicon validation', so the interviewer will probe whether you understand this cycle.; line: L6)
- [role] How do you define and track silicon validation success criteria with the hardware and test teams? (why: The must-have asks for 'silicon validation' experience, which the resume does not directly show.; line: L4)
- [role] How do you work with contract manufacturers on yield, lead times and capacity commitments? (why: The job requires 'working with contract manufacturers and supply chain', and the resume shows no hardware supplier work.; line: L8)
- [role] Tell me how you would balance a customer's feature request against a fixed silicon schedule and a limited wafer or capacity budget. (why: Hardware product decisions are constrained by fixed tape-out dates, which the job description implies through its tape-out requirement.; line: L10)
- [role] What is your experience with automotive-grade qualification such as AEC-Q100 or PPAP, and how would you plan for it? (why: The nice-to-have asks for 'automotive-grade qualification experience', which the resume does not show.; line: none)
- [role] Describe how you would write requirements for a chip so that design, verification and firmware teams can each act on them. (why: A product manager for semiconductors must turn requirements into specs, and the job description's must-have covers the product management role itself.; line: L5)
- [role] Do you have an electrical engineering background, and how do you use it day to day? (why: The job requires an 'electrical engineering degree', and the resume lists a computer engineering degree.; line: L18)
- [role] How do you measure the success of a hardware product after it reaches customers? (why: Product managers are expected to define metrics, and your analytics experience is strongest in software funnels.; line: L11)
- [role] How would you use SQL and data analysis to track product quality across production lots? (why: The resume shows SQL and Metabase analysis, which may be tested against manufacturing data.; line: L7)
- [behavioural] Tell me about a time you had to make a launch decision with incomplete data and a hard deadline. (why: Tape-out and launch timing is fixed in hardware, so interviewers test how candidates decide under deadline pressure.; line: L6)
- [behavioural] Describe a time you had to influence engineers who disagreed with your product priorities. (why: Semiconductor PMs work across hardware, firmware and validation teams with no direct authority, so influence is a likely focus.; line: L4)
- [behavioural] Tell me about a time a quality problem from a partner or supplier threatened a delivery, and what you did. (why: The job requires working with contract manufacturers and supply chain, so the interviewer will look for supplier-quality judgement.; line: L9)
- [behavioural] Describe a time you worked with a cross-functional team under a strict schedule. (why: Hardware launches depend on coordinating many functions, and the job expects that discipline.; line: L10)
- [company] Why do you want to work on semiconductor hardware rather than your current GenAI and software products? (why: The candidate's resume is focused on GenAI and SaaS, and the job is in semiconductor hardware, so the interviewer will ask about motivation.; line: L2)
- [company] What do you know about our products and our position in the semiconductor market? (why: The company brief found nothing in public sources, so the interviewer will test whether you researched them directly.; line: none)
- [company] Why Bengaluru, and what do you know about this team's role in the wider product organisation? (why: The job is posted in Bengaluru and the team's scope is not described in the brief.; line: none)
- [gaps] You have about 5 years of experience, but most of it is software and services. How do you meet the 5+ years in semiconductor or hardware product management requirement? (why: The must-have requires '5+ years in semiconductor or hardware product management' and the resume shows none in hardware.; line: L1)
- [ask_them] Where does this product sit in the tape-out schedule, and what milestones matter most for the next 12 months? (why: Asking about the schedule shows you understand the tape-out requirement in the job description.; line: none)
- [ask_them] How does the product team work with contract manufacturers and the supply chain, and who owns yield decisions? (why: The job requires working with contract manufacturers and supply chain, so clarifying ownership is useful.; line: none)
- [ask_them] Which automotive-grade qualification programmes is the team currently working through, and how is the product team involved? (why: The nice-to-have asks for automotive-grade qualification, so this question shows interest without claiming experience.; line: none)
- [ask_them] What does success look like for this role in the first six months? (why: A good closing question shows you want clear expectations, which helps in any hardware role.; line: none)

### product-strategy-consult
- [role] Walk me through how you would turn an ambiguous client problem into a product roadmap for a digital lending or AI product. (why: The must-have requirement is 'experience translating ambiguous client problems into product roadmaps', so this is the core question to expect.; line: L14)
- [role] Tell me about a time you had to present a recommendation to senior client stakeholders who disagreed with it. (why: The must-have requirement is 'client-facing communication', and the resume shows steering-meeting presentations to client leadership.; line: L14)
- [role] How would you run market and competitive research for a new AI product offering? (why: The must-have requirement lists 'market and competitive research', and the resume shows 12-vendor competitive analyses.; line: L13)
- [role] How have you worked with AI or GenAI solutions in production, and how did you know they were working? (why: The must-have requirement is 'familiarity with AI/GenAI solutions', and this is a digital and AI practice.; line: L3)
- [role] How do you evaluate whether an LLM feature is good enough to ship? (why: The role is in an AI practice and the requirement stresses familiarity with AI/GenAI solutions, so evaluation design is a likely technical probe.; line: L4)
- [role] Tell me about a product roadmap you built and how you prioritised it. (why: The must-have requirement is 'translating ambiguous client problems into product roadmaps', and the candidate should show how they prioritised work.; line: L10)
- [role] How do you use data such as funnels, cohorts or experiments to decide what to build? (why: The job focuses on product strategy, and the candidate's resume shows analytics work that a consultant would be asked to explain.; line: L7)
- [role] Have you helped define the technical requirements for an API or integration product? (why: The role centres on product strategy for digital products, and interviewers often probe technical product depth.; line: L5)
- [behavioural] Describe a time you had to influence engineers or stakeholders who did not report to you. (why: The candidate led a cross-functional pod without direct authority, which is a common behavioural probe for product roles.; line: L10)
- [behavioural] Tell me about a launch that had significant risk and how you managed it. (why: The candidate ran a 1.2M record migration with zero reconciliation breaks, which interviewers often ask about in behavioural rounds.; line: L6)
- [behavioural] Tell me about a time an experiment or a plan did not work out as expected. (why: Consulting and product interviews routinely ask about failure and learning, and the resume contains experimentation work.; line: L11)
- [behavioural] Describe a time you worked with a risk or compliance team on a constraint. (why: The candidate partnered with risk and operations on KYC checks, which fits a consulting interviewer's interest in constraint handling.; line: L12)
- [company] Why do you want to join a digital and AI practice in consulting rather than stay in a product role? (why: The job is a consulting role in a digital and AI practice in Mumbai, so the interviewer will want to know the motivation for the switch.; line: L1)
- [company] What do you know about our practice and the clients we work with? (why: The company brief found no public information, so the candidate must rely on the job description alone and should say so.; line: none)
- [gaps] Have you worked in a formal consulting firm with the billing and staffing structure that comes with it? (why: The must-have requirement lists consulting experience, and the resume shows consulting-style client work but no named consulting firm.; line: L13)
- [gaps] Have you prototyped solutions yourself, for example in code or no-code tools? (why: Hands-on prototyping is listed as a nice-to-have, and the resume shows no explicit prototyping work beyond specs and Figma.; line: L17)
- [gaps] You have an engineering degree; are you from a top institute, and how does that matter to this role? (why: The nice-to-have requirement names an engineering degree from a top institute, and the resume shows a B.E. from a regional college.; line: L18)
- [gaps] How much experience do you have in the fintech or banking domain? (why: The job focuses on digital lending clients, and the resume shows only one banking-related consulting project.; line: L13)
- [ask_them] Which kinds of client problems does the digital and AI practice see most often, and what does a typical engagement look like? (why: The company brief found nothing public, so asking about the practice's work is the best way to learn about the company.; line: none)
- [ask_them] How does the team measure success on an AI engagement once a client has a product in production? (why: The role requires familiarity with AI/GenAI solutions, and asking about outcome measures shows you think about evaluation.; line: none)
- [ask_them] What does a consultant's first 90 days look like here, and who would I work with most closely? (why: The role is a new consulting hire in Mumbai, so the candidate needs to understand the onboarding and team structure.; line: none)

### ios-engineer
- [role] How would you structure a Swift and SwiftUI app so that state, navigation and networking stay testable? (why: The job requires 'building iOS apps in Swift and SwiftUI', and the resume shows no iOS app work, so the interviewer will probe architecture knowledge.; line: none)
- [role] Walk me through how you would use Core Data with background contexts and concurrency without blocking the main thread. (why: The must-have asks for 'deep knowledge of Core Data, concurrency', which the resume does not cover.; line: none)
- [role] How do you profile and fix performance problems in an iOS app, for example scroll jank or memory growth? (why: The job asks for 'performance profiling' and the resume lists no iOS profiling experience.; line: none)
- [role] How do you write unit and UI tests with XCTest, and what do you choose not to test? (why: The job requires 'unit and UI testing with XCTest', and the resume only shows test strategy for a data migration, not XCTest.; line: L6)
- [role] Tell me about an App Store app you have published. What was your role in the release? (why: The must-have requires 'published apps on the App Store', which the resume does not show.; line: L2)
- [role] How would you design a payments or ledger feature in a fintech app so that it stays correct when the network is unreliable? (why: The role is fintech and the resume shows a ledger migration with zero reconciliation breaks, which is directly relevant.; line: L6)
- [role] How do you consume REST APIs and webhooks from a mobile client, including versioning and error handling? (why: The resume shows REST API and webhook specs, which the interviewer may use to check mobile-side integration knowledge.; line: L5)
- [behavioural] Tell me about a time you shipped something under a tight deadline and had to cut scope. (why: A senior role in a fintech team will weigh judgement under pressure, and the resume has several launches to draw on.; line: L3)
- [behavioural] Describe a disagreement with engineering about quality or risk and how you resolved it. (why: The job is senior, and the resume shows work with engineering on hallucination reviews and risk teams on KYC.; line: L4)
- [behavioural] Tell me about a time you led people who did not report to you. (why: The role is senior and the resume shows leading a cross-functional pod, which the interviewer will probe.; line: L10)
- [behavioural] How did you handle a major mistake or an incident in production? (why: Fintech interviewers look for ownership of incidents, and the migration and copilot work give relevant examples.; line: L6)
- [company] Why do you want to work on a fintech product in Pune? (why: The job is for a fintech company in Pune, and the brief found no public company facts, so the answer must rest on the role and your background.; line: L13)
- [company] What do you know about our product and the customers we serve? (why: The company brief found nothing, so the interviewer will check whether you researched them.; line: none)
- [company] Where do you see mobile fintech heading over the next two years? (why: A fintech interviewer is likely to ask about the market, and the brief gives no facts to rely on.; line: L13)
- [gaps] You have no App Store app listed. Can you show that you can ship a native iOS app? (why: The must-have requires 'published apps on the App Store', and the resume does not show any published iOS app.; line: L2)
- [gaps] You have about five years of experience. How much of that is building iOS apps in Swift and SwiftUI? (why: The must-have requires '5+ years building iOS apps in Swift and SwiftUI', and the resume shows about 5 years of product management with no iOS development.; line: L1)
- [gaps] Your background is product management. Why should we hire you as an engineer? (why: The job is an engineering role, and the resume shows a product manager with 'about 5 years of full-time experience'.; line: L16)
- [ask_them] How is the iOS team structured, and how do you split work between feature delivery and platform or performance work? (why: The role is senior and includes performance profiling and concurrency, so the interviewer will expect you to ask about ownership.; line: none)
- [ask_them] What does success look like for this role in the first six months? (why: A senior hire is expected to have clear goals, and this question shows that you plan around outcomes.; line: none)
- [ask_them] How does the team test iOS releases today, and where do XCTest UI tests fit into the pipeline? (why: The job requires 'unit and UI testing with XCTest', so asking about the current test setup shows you take quality seriously.; line: L6)

### growth-pm-d2c
- [role] Walk me through how you would design and run an A/B test for a checkout or reactivation flow for a D2C brand, from hypothesis to decision. (why: The job requires "experiment design and A/B testing", so the interviewer will likely probe the full test process.; line: L11)
- [role] Which lifecycle or retention programmes would you build first for a D2C customer base, and how would you measure them? (why: The must-have list names "lifecycle/retention programmes" as a core requirement.; line: L7)
- [role] How would you use SQL and tools like Mixpanel, PostHog or Amplitude to find where customers drop off in a purchase funnel? (why: The job asks for "strong SQL and analytics (Mixpanel/PostHog/Amplitude)" and the resume shows only Amplitude and Metabase.; line: L7)
- [role] How do you work with performance marketing teams on acquisition, and how do you keep growth experiments from conflicting with paid campaigns? (why: The job requires "performance marketing collaboration", which the resume does not directly show.; line: L10)
- [role] Describe how you would prioritise growth experiments when traffic and engineering capacity are limited. (why: A growth PM at a D2C brand must choose among many ideas, and the role calls for "experiment design" under constraints.; line: L10)
- [behavioural] Tell me about a time an experiment result surprised you or failed. What did you do next? (why: Experiment-heavy growth roles routinely ask how a candidate handles negative or ambiguous results.; line: L4)
- [behavioural] Describe a time you influenced a team that did not report to you to change priorities. (why: Growth work depends on engineering, design and marketing, and the interviewer will test influence without authority.; line: L9)
- [behavioural] Tell me about a time you had to make a decision with incomplete data. (why: Early-stage D2C teams often lack clean data, so the interviewer may test judgement under uncertainty.; line: L14)
- [behavioural] Describe a time you had to ship a feature under a tight deadline, and how you balanced speed with quality. (why: Growth roles value fast iteration, and the resume shows delivery under deadline pressure.; line: L6)
- [company] Why do you want to work on a D2C consumer brand in Mumbai specifically? (why: The job describes a D2C consumer brand in Mumbai, and the company brief found no public information to draw on.; line: none)
- [company] What do you know about our customers and how they buy from us? (why: A D2C interviewer will expect you to know the brand, but the company brief found no public sources.; line: none)
- [company] How would you grow repeat purchases for a consumer brand competing in a crowded market? (why: The company brief is empty, so the interviewer will likely test general D2C growth thinking.; line: L11)
- [gaps] Do you have experience with D2C or e-commerce products? (why: The nice-to-have list asks for "D2C or e-commerce background", and the resume shows only B2B, marketplace and consulting work.; line: L8)
- [gaps] You have less than the 3 years of growth or product experience we ask for in growth roles. How do you see that? (why: The must-have requires "3+ years in growth or product roles", and the resume's product experience is about five years but spans several domains.; line: L1)
- [gaps] Your recent work is GenAI and B2B SaaS. How would you translate that into consumer growth? (why: The job is consumer-focused, while the resume is mostly B2B SaaS and GenAI, so the interviewer may test the transition.; line: L2)
- [gaps] Have you worked directly with a performance marketing team on paid acquisition? (why: The must-have requires "performance marketing collaboration", which the resume does not show.; line: none)
- [gaps] Have you used Mixpanel or PostHog? (why: The job names Mixpanel and PostHog, while the resume lists only Amplitude and Metabase.; line: L16)
- [ask_them] What does success look like for this role in its first six months? (why: It shows you want clear accountability, and the interviewer is likely to care about measurable growth outcomes.; line: none)
- [ask_them] How is the growth team organised, and how does it work with performance marketing and engineering? (why: The job requires collaboration with performance marketing, so the team structure affects how you would work.; line: none)
- [ask_them] Which experimentation and analytics tools does the team use today, and how mature is the testing culture? (why: The job names Mixpanel, PostHog and Amplitude, so the interviewer's stack and maturity matter to you.; line: none)
- [ask_them] What is the biggest growth problem the brand is trying to solve this year? (why: The company brief is empty, so asking directly about current priorities gives you the context you lack.; line: none)
